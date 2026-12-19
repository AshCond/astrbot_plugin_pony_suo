"""嗦蹄子（astrbot_plugin_pony_suo）：@群友「嗦」TA 的蹄子，记战绩。

v2.0.0 的教训是复杂度本身会引入 bug，所以 v3 继续沿用 v1/v2 的骨架：
单文件、event_message_type(ALL)、严格命令匹配。新增玩法都挂在这套匹配上，
每条命令都有回归测试。

v3.0.0 新增：
- 随机事件：暴击 / 闪避 / 反击
- 每日首嗦加成
- 今日蹄运（每日确定性抽签，影响暴击率）
- 群排行榜
- 帮助命令
- 改名 astrbot_plugin_pony_suo，旧 id 的战绩按最大值合并继承
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import tempfile
import time
from pathlib import Path
from typing import Any

import astrbot.api.message_components as Comp
from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star
from astrbot.core.utils.astrbot_path import get_astrbot_data_path

PLUGIN_ID = "astrbot_plugin_pony_suo"
OLD_PLUGIN_ID = "astrbot_plugin_suosuo"
VERSION = "3.0.0"

# 旧存档文件名沿用 v1/v2，改名后数据目录变了，但文件名不变。
LEGACY_FILE = "suo_list.json"
GROUPED_FILE = "suo_list_by_group.json"
DAILY_FILE = "daily_state.json"

DEFAULT_SUO = "嗦"
DEFAULT_STATS = "嗦蹄战绩"
DEFAULT_BOARD = "嗦蹄榜"
DEFAULT_FORTUNE = "嗦蹄运势"
DEFAULT_HELP = "嗦蹄帮助"

RECORD_KEYS = ("suo", "suoed", "crit", "dodge", "counter")

EVENT_NORMAL = "normal"
EVENT_CRIT = "crit"
EVENT_DODGE = "dodge"
EVENT_COUNTER = "counter"

# 今日蹄运档位：名字 / 文案 / 对暴击率的加成（百分点）/ 权重（合计 100）。
FORTUNE_LEVELS = (
    {"name": "大吉", "text": "蹄香四溢，嗦谁谁不躲", "bonus": 15, "weight": 10},
    {"name": "中吉", "text": "手气在线，蹄子带风", "bonus": 8, "weight": 20},
    {"name": "小吉", "text": "平平稳稳，偶尔有惊喜", "bonus": 3, "weight": 30},
    {"name": "平", "text": "不咸不淡，照常嗦就好", "bonus": 0, "weight": 30},
    {"name": "小凶", "text": "蹄子有点滑，小心被反嗦", "bonus": -5, "weight": 10},
)

SUO_NORMAL_TEXT = "的蹄子被嗦了，ta 被嗦了 {suoed} 次"
SUO_CRIT_TEXT = "的蹄子被嗦得直冒火星！暴击，被嗦 +2 次（共 {suoed} 次）"
SUO_DODGE_TEXT = "灵巧地躲开了，这一嗦落空（成功闪避 {dodge} 次）"
SUO_COUNTER_TEXT = "反手嗦了你一口！你被嗦 +1 次（ta 反击 {counter} 次）"
SUO_DAILY_BONUS_TEXT = "\n今日首嗦加成，额外 +1 次"


class PonySuoPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig) -> None:
        super().__init__(context)
        self.config = config
        self.data_dir = Path(get_astrbot_data_path()) / "plugin_data" / PLUGIN_ID

        prefix_group = _group(config, "命令前缀")
        raw = prefix_group.get("prefix", ["."])
        # 空串必须丢掉：startswith("") 恒真，任何消息都会进到这里。
        if isinstance(raw, list):
            self.prefixes = [p.strip() for p in raw if isinstance(p, str) and p.strip()]
        else:
            self.prefixes = ["."]
        if not self.prefixes:
            self.prefixes = ["."]

        name_group = _group(config, "命令名称")
        if isinstance(config, dict) and not isinstance(config.get("命令名称"), dict):
            config["命令名称"] = name_group
        # 命令名同样不能是空串，否则 startswith(prefix + "") 恒真。
        self.suo_command = _clean(name_group.get("suo_command"), DEFAULT_SUO)
        self.stats_command = _clean(name_group.get("stats_command"), DEFAULT_STATS)
        self.board_command = _clean(name_group.get("board_command"), DEFAULT_BOARD)
        self.fortune_command = _clean(name_group.get("fortune_command"), DEFAULT_FORTUNE)
        self.help_command = _clean(name_group.get("help_command"), DEFAULT_HELP)

        # 存量配置里可能存着 v1.0 的错字「嗦啼战绩」。配置项的值优先于默认值，
        # 所以光改 DEFAULT_* 不够——用户配置里的旧值照样生效。
        # 这里把它就地纠正并记一笔，用户不必手动去配置页改。
        corrected = False
        for key, value in (
            ("suo_command", self.suo_command),
            ("stats_command", self.stats_command),
            ("board_command", self.board_command),
            ("fortune_command", self.fortune_command),
            ("help_command", self.help_command),
        ):
            if name_group.get(key) != value:
                name_group[key] = value
                corrected = True
        if corrected:
            try:
                if hasattr(self.config, "save_config"):
                    self.config.save_config()
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"嗦蹄子：自动更正配置里的命令名失败（不影响使用）：{exc}")

        self.data = self._load()
        # 合并旧 id 数据 / 补齐新字段后立即落到新目录，保证升级后数据就位。
        self._save()

    # ---------- 数据 ----------

    def _today_str(self) -> str:
        return time.strftime("%Y-%m-%d")

    def _old_data_dir(self) -> Path:
        return Path(get_astrbot_data_path()) / "plugin_data" / OLD_PLUGIN_ID

    def _load(self) -> dict[str, Any]:
        """读新目录，并把旧 id 目录与 v1.0 老档按「取最大值」合并进来。

        返回 {"grouped": {群号: {QQ: 记录}}, "legacy": {QQ: 记录}, "daily": {群号: {QQ: 日期}}}。

        - grouped：新目录优先；旧 id 目录（astrbot_plugin_suosuo）里的同群同人
          按每个计数取最大值合并，避免改名/升级期间旧实例还在写旧目录时丢数据。
        - legacy：v1.0 的 suo_list.json，只读继承；某个 QQ 第一次在本群出现时取它的数字。
        - daily：每日首嗦记录，按群隔离。
        """
        new_dir = self.data_dir
        old_dir = self._old_data_dir()
        grouped = _read_json(new_dir / GROUPED_FILE)
        old_grouped = _read_json(old_dir / GROUPED_FILE)
        if old_grouped:
            logger.info(f"嗦蹄子：发现旧版 {OLD_PLUGIN_ID} 战绩，按最大值合并继承")
        grouped = _merge_grouped(grouped, old_grouped)

        legacy = _read_json(new_dir / LEGACY_FILE) or _read_json(old_dir / LEGACY_FILE)
        if legacy:
            logger.info(f"嗦蹄子：已载入 {len(legacy)} 条 v1.0 历史战绩（只读继承）")

        daily = _read_json(new_dir / DAILY_FILE)
        return {"grouped": grouped, "legacy": legacy, "daily": daily}

    def _bucket(self, group_id: str) -> dict[str, dict[str, int]]:
        return self.data["grouped"].setdefault(str(group_id or "private"), {})

    def _record(self, group_id: str, qq: str) -> dict[str, int]:
        """取某人在某群的记录。没有就用 v1.0 的数字作起点。"""
        bucket = self._bucket(group_id)
        key = str(qq)
        rec = bucket.get(key)
        if rec is None:
            old = self.data["legacy"].get(key) or {}
            rec = _make_record(old)
        else:
            rec = _make_record(rec)
        bucket[key] = rec
        return rec

    def get_record(self, group_id: str, qq: str) -> dict[str, int]:
        return dict(self._record(group_id, qq))

    def _save(self) -> None:
        """原子写。临时文件 + rename，半路崩了也不会留下半个坏文件。"""
        self._write_json(self.data_dir / GROUPED_FILE, self.data["grouped"])
        self._write_json(self.data_dir / DAILY_FILE, self.data["daily"])

    def _write_json(self, path: Path, payload: Any) -> None:
        temp = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", delete=False, dir=path.parent, suffix=".tmp"
            ) as tf:
                json.dump(payload, tf, ensure_ascii=False, indent=2)
                tf.flush()
                os.fsync(tf.fileno())
                temp = Path(tf.name)
            temp.replace(path)
            temp = None
        except OSError as exc:
            logger.error(f"嗦蹄子保存 {path.name} 失败：{exc}")
        finally:
            if temp is not None and temp.exists():
                try:
                    temp.unlink()
                except OSError:
                    pass

    # ---------- 入口 ----------
    #
    # 保持 v1.0 的注册方式：event_message_type(ALL)。
    # 它让每条消息都进来，所以下面的判断必须够严——
    # 不匹配就 return，绝不停事件、绝不产生回复。

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def command(self, event: AstrMessageEvent):
        hit = self._match(event)
        if hit is None:
            return
        handler, arg = hit

        # 命中后立刻停事件。不停的话 AstrBot 会因为「有结果但没停止」
        # 再调一次 LLM，用户会收到两份回复。
        event.stop_event()

        async for result in handler(event, arg):
            yield result

    def _match(self, event: AstrMessageEvent):
        """返回 (处理函数, 参数)，不匹配返回 None。

        ## 判「后面带的是不是 @ 人」靠消息链，不靠 message_str

        不同平台把 @ 渲染成文本的方式不一样：有的是 `@小王`，
        有的渲染成 `[At:222]`。猜错了就是「命令失灵」——
        所以直接问消息链「有没有 At 组件」，那才是权威答案，
        与平台、与 message_str 怎么拼都无关。

        命令名后面必须跟空白/结束符/At，所以 `.嗦粉` 不会被当成 `.嗦`。
        """
        text = (event.get_message_str() or "").strip()
        if not text:
            return None

        has_at = _first_at(event) is not None
        # 长命令优先：`嗦` 是 `嗦蹄战绩` 的前缀，反过来就会被短命令吃掉。
        commands = [
            (self.stats_command, self._stats, False),
            (self.board_command, self._board, True),
            (self.fortune_command, self._fortune, True),
            (self.help_command, self._help, True),
            (self.suo_command, self._suo, False),
        ]
        commands.sort(key=lambda x: len(x[0]), reverse=True)

        for prefix in self.prefixes:
            if not text.startswith(prefix):
                continue
            rest = text[len(prefix):]
            # 前缀对上了但没匹配到命令：不再退回裸命令，
            # 否则 `.嗦粉` 会被当成裸的 `嗦`。
            return _match_command(rest, commands, has_at)

        # 没带前缀的形态。AstrBot 会先剥掉全局 wake_prefix，
        # 所以用户敲 `.嗦` 到这里时 text 已经变成 `嗦` 了。
        return _match_command(text, commands, has_at)

    # ---------- 指令 ----------

    async def _suo(self, event: AstrMessageEvent, arg: str = ""):
        """嗦 @群友。"""
        target = _first_at(event)
        if target is None:
            yield event.plain_result("你需要@一名群友哦")
            return

        actor = str(event.get_sender_id())
        group_id = _group_id(event)
        if target == actor:
            yield event.plain_result("自己嗦自己，格局小了")
            return

        fun = _group(self.config, "娱乐")
        events_enabled = _cfg_bool(fun, "events_enabled", True)
        fortune_enabled = _cfg_bool(fun, "fortune_enabled", True)
        daily_enabled = _cfg_bool(fun, "daily_first_bonus", True)

        today = self._today_str()
        base_crit = _cfg_int(fun, "crit_rate", 15)
        dodge_rate = _cfg_int(fun, "dodge_rate", 10)
        counter_rate = _cfg_int(fun, "counter_rate", 10)
        crit_rate = base_crit
        if fortune_enabled:
            crit_rate += fortune_for(today, actor)["bonus"]

        outcome = EVENT_NORMAL
        if events_enabled:
            outcome = roll_event(crit_rate, dodge_rate, counter_rate, random.random())

        target_rec = self._record(group_id, target)
        actor_rec = self._record(group_id, actor)
        daily_bucket = self.data["daily"].setdefault(str(group_id or "private"), {})
        first_today = daily_bucket.get(actor) != today

        if outcome == EVENT_CRIT:
            target_rec["suoed"] += 2
            actor_rec["suo"] += 1
            actor_rec["crit"] += 1
        elif outcome == EVENT_DODGE:
            target_rec["dodge"] += 1
        elif outcome == EVENT_COUNTER:
            target_rec["suo"] += 1
            target_rec["counter"] += 1
            actor_rec["suoed"] += 1
        else:
            target_rec["suoed"] += 1
            actor_rec["suo"] += 1

        bonus_applied = False
        if daily_enabled and first_today and outcome in (EVENT_NORMAL, EVENT_CRIT):
            target_rec["suoed"] += 1
            daily_bucket[actor] = today
            bonus_applied = True

        if outcome == EVENT_CRIT:
            message = SUO_CRIT_TEXT.format(suoed=target_rec["suoed"])
        elif outcome == EVENT_DODGE:
            message = SUO_DODGE_TEXT.format(dodge=target_rec["dodge"])
        elif outcome == EVENT_COUNTER:
            message = SUO_COUNTER_TEXT.format(counter=target_rec["counter"])
        else:
            message = SUO_NORMAL_TEXT.format(suoed=target_rec["suoed"])
        self._save()

        chain: list[Any] = []
        url = _avatar(_group(self.config, "话术").get("avatar_template"), target)
        if url:
            chain.append(Comp.Image.fromURL(url))
        chain.append(Comp.At(qq=target))
        chain.append(Comp.Plain(message))
        if bonus_applied:
            chain.append(Comp.Plain(SUO_DAILY_BONUS_TEXT))
        yield event.chain_result(chain)

    async def _stats(self, event: AstrMessageEvent, arg: str = ""):
        """查战绩：@ 指定别人，不 @ 查自己。

        排版上做成**一条** Plain 段里用换行分隔，而不是每行一个 Plain：
        QQ 客户端会把多个 Plain 段渲染成多条消息，看着很散。
        """
        group_id = _group_id(event)
        target = _first_at(event) or str(event.get_sender_id())
        rec = self.get_record(group_id, target)

        phrases = _group(self.config, "话术")
        tiers = _group(self.config, "档位")

        title = _tier(tiers.get("title_tiers"), rec["suoed"])
        comment = _tier(tiers.get("comment_tiers"), rec["suo"])
        rank = self._rank_in_group(group_id, rec["suoed"])

        vals = {"name": target, "rank": rank or ""}
        header = _fill(_render(phrases.get("stats_header"), "嗦蹄战绩"), **vals)
        title_line = _fill(_render(phrases.get("stats_title"), "称号：{text}"),
                           text=title, **vals)
        suo_line = _fill(_render(phrases.get("stats_suo"), "嗦人：{count} 次"),
                         count=rec["suo"], **vals)
        suoed_line = _fill(_render(phrases.get("stats_suoed"), "被嗦：{count} 次"),
                           count=rec["suoed"], **vals)
        comment_line = _fill(_render(phrases.get("stats_comment"), "评价：{text}"),
                             text=comment, **vals)
        events_line = _fill(
            _render(phrases.get("stats_events"), "暴击：{crit} 次　闪避：{dodge} 次　反击：{counter} 次"),
            crit=rec["crit"], dodge=rec["dodge"], counter=rec["counter"], **vals,
        )
        rank_line = f"排行：本群第 {rank} 名被嗦" if rank else ""

        # 多行排版合并成一条 Plain 段——QQ 客户端会把多个 Plain 段渲染成多条消息。
        lines = [
            f"{header}　{title_line}",
            f"{suo_line}　{suoed_line}",
            f"{comment_line}　{rank_line}",
            events_line,
        ]
        body = "\n".join(x for x in lines if x.strip())

        chain: list[Any] = []
        url = _avatar(phrases.get("avatar_template"), target)
        if url:
            chain.append(Comp.Image.fromURL(url))
        chain.append(Comp.At(qq=target))
        chain.append(Comp.Plain(body))
        yield event.chain_result(chain)

    async def _board(self, event: AstrMessageEvent, arg: str = ""):
        """本群排行榜。默认被嗦榜，参数带「嗦人」看嗦人榜。"""
        group_id = _group_id(event)
        phrases = _group(self.config, "话术")
        fun = _group(self.config, "娱乐")
        size = max(1, min(_cfg_int(fun, "board_size", 5), 20))

        text = (arg or "").strip()
        mode = "suoed"
        if "嗦人" in text or "输出" in text:
            mode = "suo"

        bucket = self._bucket(group_id)
        rows = [
            (str(qq), _make_record(rec))
            for qq, rec in bucket.items()
            if isinstance(rec, dict)
        ]
        rows = [(qq, rec) for qq, rec in rows if rec[mode] > 0]
        rows.sort(key=lambda item: (-item[1][mode], item[0]))
        top = rows[:size]

        if not top:
            yield event.plain_result(
                _render(phrases.get("board_empty"), "本群还没有人嗦过蹄子")
            )
            return

        header = _render(phrases.get("board_header"), "嗦蹄榜")
        label = "被嗦榜" if mode == "suoed" else "嗦人榜"
        chain: list[Any] = [Comp.Plain(f"{header} · {label}")]
        for i, (qq, rec) in enumerate(top, 1):
            chain.append(Comp.Plain(f"\n{i}. "))
            chain.append(Comp.At(qq=qq))
            chain.append(Comp.Plain(f" {rec[mode]} 次"))

        me = str(event.get_sender_id())
        my = _make_record(bucket.get(me, {}))
        if my[mode] > 0:
            ahead = sum(1 for _, rec in rows if rec[mode] > my[mode])
            chain.append(Comp.Plain(f"\n你的名次：第 {ahead + 1} 名（{my[mode]} 次）"))
        yield event.chain_result(chain)

    async def _fortune(self, event: AstrMessageEvent, arg: str = ""):
        """今日蹄运：每天每人一签，影响当天嗦人的暴击率。"""
        target = _first_at(event) or str(event.get_sender_id())
        phrases = _group(self.config, "话术")
        fun = _group(self.config, "娱乐")
        level = fortune_for(self._today_str(), target)
        base = _cfg_int(fun, "crit_rate", 15)
        fortune_enabled = _cfg_bool(fun, "fortune_enabled", True)
        bonus = level["bonus"] if fortune_enabled else 0
        rate = _clamp_rate(base + bonus)

        header = _fill(_render(phrases.get("fortune_header"), "今日蹄运：{text}"),
                       text=level["name"])
        comment = _fill(_render(phrases.get("fortune_comment"), "{text}"),
                        text=level["text"])
        rate_line = _fill(
            _render(phrases.get("fortune_rate"), "今日暴击率：{rate}%（基础 {base}% + 运势 {bonus}%）"),
            rate=rate, base=base, bonus=bonus,
        )
        body = "\n".join([header, comment, rate_line])

        chain: list[Any] = []
        url = _avatar(phrases.get("avatar_template"), target)
        if url:
            chain.append(Comp.Image.fromURL(url))
        if _first_at(event):
            chain.append(Comp.At(qq=target))
        chain.append(Comp.Plain(body))
        yield event.chain_result(chain)

    async def _help(self, event: AstrMessageEvent, arg: str = ""):
        prefix = self.prefixes[0] if self.prefixes else "."
        lines = [
            "嗦蹄子 · 帮助",
            f"{prefix}{self.suo_command} @群友 —— 嗦一口，可能暴击/闪避/反击",
            f"{prefix}{self.stats_command} [@群友] —— 查战绩",
            f"{prefix}{self.board_command} [嗦人|被嗦] —— 看本群排行",
            f"{prefix}{self.fortune_command} [@群友] —— 今日蹄运（影响暴击率）",
            f"{prefix}{self.help_command} —— 这份帮助",
        ]
        yield event.plain_result("\n".join(lines))

    def _rank_in_group(self, group_id: str, value: int) -> int:
        """本群按被嗦次数排第几（从 1 起）。同分同名次。

        做法是数「比自己次数高的人数」再 +1：
            9 次、5 次、1 次 → 9 那个人是第 1，5 那个人是第 2
        """
        bucket = self._bucket(group_id)
        ahead = sum(
            1 for r in bucket.values()
            if isinstance(r, dict) and _as_int(r.get("suoed")) > value
        )
        return ahead + 1

    # ---------- 生命周期 ----------

    async def terminate(self) -> None:
        self._save()


def _match_command(rest: str, commands, has_at: bool):
    """在剥掉前缀（或没前缀）的文本里找命令。

    放行条件：命令名后面是结束符、空白、@，或消息链里确实带了 @。
    拦下来的是「命令词 + 中文」那类日常聊天（嗦粉、嗦一口）。
    allow_arg=True 的命令（榜/运势/帮助）允许任意文本参数。
    """
    for name, handler, allow_arg in commands:
        if rest == name:
            return handler, ""
        # 命令名后面立刻跟 @（平台可能渲染成 `[At:222]` 或 `@小王`）
        if rest.startswith(name + "@") or rest.startswith(name + "["):
            return handler, ""
        if rest.startswith(name + " ") or rest.startswith(name + "\t") or rest.startswith(name + "　"):
            tail = rest[len(name):].strip()
            # 后面是空白：消息链里有 At 就放行（@ 已被平台渲染成文本了）
            if allow_arg or has_at:
                return handler, tail
            # 没 At 的话，只放行常见的 @ 写法；其余当日常聊天
            if tail.startswith("@") or tail.startswith("["):
                return handler, tail
    return None


# ---------- 小工具 ----------


def _clean(value: Any, fallback: str) -> str:
    """命令名清洗。

    1) 空串会让 startswith 恒真（任何消息都命中），必须回退；
    2) v1.0 的默认值带错字（啼 vs 蹄），存量配置里存的就是那个错字，
       用户敲的却是「嗦蹄」——所以顺手纠过来。
    """
    if not isinstance(value, str):
        return fallback
    name = value.strip()
    if not name:
        return fallback
    return name.replace("\u557c", "\u8e44")   # 啼 -> 蹄


def _group(config: Any, name: str) -> dict[str, Any]:
    value = config.get(name, {}) if isinstance(config, dict) else {}
    return value if isinstance(value, dict) else {}


def _cfg_int(group: dict[str, Any], key: str, default: int) -> int:
    value = group.get(key, default)
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _cfg_bool(group: dict[str, Any], key: str, default: bool) -> bool:
    value = group.get(key, default)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def _group_id(event: AstrMessageEvent) -> str:
    return str(event.get_group_id() or "")


def _first_at(event: AstrMessageEvent) -> str | None:
    """消息里第一个 @ 的人。

    v1.0 写死 `message_chain[1]`，前面插进表情/图片就取不到。
    这里遍历整条链，而且用鸭子类型而非 isinstance——
    At 类在重装/多次 import 后可能是不同的类对象，isinstance 会静默失效。
    """
    for comp in event.message_obj.message:
        qq = getattr(comp, "qq", None)
        if qq is None:
            continue
        if type(comp).__name__.lower().startswith("at"):
            return str(qq) or None
    return None


def _avatar(template: Any, qq: str) -> str:
    """头像地址。协议不对就退掉——AstrBot 的 Image.fromURL 只接受
    http/https 开头的地址，不合格会抛异常，把整个命令打挂。"""
    if not isinstance(template, str) or not template:
        return ""
    url = template.replace("{qq}", str(qq)).replace("{id}", str(qq))
    return url if url.startswith(("http://", "https://")) else ""


def _fill(template: str, **values) -> str:
    """替换文案里的 {count} / {text} 这类占位符。

    配置里写「{count} 次」，实际发出去必须把 {count} 换成数字——
    之前直接把配置串原样发出去了，用户看到的是一串「{count}」。
    """
    out = template
    for key, value in values.items():
        out = out.replace("{" + key + "}", str(value))
    return out


def _render(template: Any, fallback: str) -> str:
    return template if isinstance(template, str) and template else fallback


def _tier(tiers: Any, value: int) -> str:
    """按阈值查档位，取命中数值的最高档。"""
    if not isinstance(tiers, list):
        return ""
    usable = []
    for item in tiers:
        if not isinstance(item, dict) or not isinstance(item.get("text"), str):
            continue
        if "min" not in item:
            continue
        usable.append((_as_int(item.get("min")), item["text"]))
    if not usable:
        return ""
    usable.sort(key=lambda p: p[0], reverse=True)
    for threshold, text in usable:
        if value >= threshold:
            return text
    return usable[-1][1]


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _make_record(raw: Any) -> dict[str, int]:
    source = raw if isinstance(raw, dict) else {}
    return {key: _as_int(source.get(key)) for key in RECORD_KEYS}


def _merge_grouped(primary: Any, legacy: Any) -> dict[str, dict[str, dict[str, int]]]:
    """把两份 {群: {QQ: 记录}} 按每个计数取最大值合并。"""
    merged: dict[str, dict[str, dict[str, int]]] = {}
    for source in (primary, legacy):
        if not isinstance(source, dict):
            continue
        for group_id, bucket in source.items():
            if not isinstance(bucket, dict):
                continue
            target = merged.setdefault(str(group_id), {})
            for qq, rec in bucket.items():
                if not isinstance(rec, dict):
                    continue
                incoming = _make_record(rec)
                current = target.get(str(qq))
                if current is None:
                    target[str(qq)] = incoming
                else:
                    for key in RECORD_KEYS:
                        current[key] = max(current[key], incoming[key])
    return merged


def _clamp_rate(value: Any) -> int:
    return max(0, min(100, _as_int(value)))


def roll_event(crit_rate: Any, dodge_rate: Any, counter_rate: Any, roll: float) -> str:
    """按概率判定本次嗦人的随机事件。roll 取 [0, 1)。"""
    crit = _clamp_rate(crit_rate)
    dodge = _clamp_rate(dodge_rate)
    counter = _clamp_rate(counter_rate)
    total = crit + dodge + counter
    if total > 100:
        crit = crit * 100 / total
        dodge = dodge * 100 / total
        counter = counter * 100 / total
    r = min(max(float(roll), 0.0), 0.999999)
    if r < crit / 100:
        return EVENT_CRIT
    if r < (crit + dodge) / 100:
        return EVENT_DODGE
    if r < (crit + dodge + counter) / 100:
        return EVENT_COUNTER
    return EVENT_NORMAL


def fortune_for(date_str: str, qq: str) -> dict[str, Any]:
    """当天该 QQ 的蹄运档位。同一天同一人结果固定。"""
    digest = hashlib.sha256(f"{date_str}:{qq}".encode("utf-8")).hexdigest()
    roll = int(digest[:8], 16) % 100
    acc = 0
    for level in FORTUNE_LEVELS:
        acc += level["weight"]
        if roll < acc:
            return level
    return FORTUNE_LEVELS[-1]


def _read_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            payload = json.load(f)
    except (json.JSONDecodeError, OSError) as exc:
        logger.error(f"嗦蹄子读取 {path.name} 失败：{exc}，按空数据处理")
        return {}
    return payload if isinstance(payload, dict) else {}
