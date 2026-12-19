"""嗦蹄子（astrbot_plugin_pony_suo）：@群友「嗦」TA 的蹄子，记战绩。

v2.0.0 的教训是复杂度本身会引入 bug，所以 v3/v4 继续沿用 v1/v2 的骨架：
单文件、event_message_type(ALL)、严格命令匹配。新增玩法都挂在这套匹配上，
每条命令都有回归测试。

v3.0.0：随机事件（暴击/闪避/反击）、每日首嗦加成、今日蹄运、群排行榜、帮助。

v4.0.0：成长系统——蹄币、商店道具（暴击辣椒/闪避护符/反击蹄铁）、
每日任务、成就；战绩页显示蹄币与成就进度。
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
VERSION = "4.0.0"

# 旧存档文件名沿用 v1/v2，改名后数据目录变了，但文件名不变。
LEGACY_FILE = "suo_list.json"
GROUPED_FILE = "suo_list_by_group.json"
DAILY_FILE = "daily_state.json"

DEFAULT_SUO = "嗦"
DEFAULT_STATS = "嗦蹄战绩"
DEFAULT_BOARD = "嗦蹄榜"
DEFAULT_FORTUNE = "嗦蹄运势"
DEFAULT_HELP = "嗦蹄帮助"
DEFAULT_SHOP = "嗦蹄商店"
DEFAULT_TASKS = "嗦蹄任务"
DEFAULT_ACHIEVEMENTS = "嗦蹄成就"

INT_KEYS = ("suo", "suoed", "crit", "dodge", "counter", "coins")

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

ITEMS = (
    {"id": "chili", "name": "暴击辣椒", "price": 8, "desc": "下一次嗦人必定暴击"},
    {"id": "charm", "name": "闪避护符", "price": 10, "desc": "下一次被嗦必定闪避"},
    {"id": "iron", "name": "反击蹄铁", "price": 12, "desc": "下一次被嗦必定反击"},
)
ITEMS_BY_ID = {item["id"]: item for item in ITEMS}
ITEM_ALIASES = {
    "chili": "chili", "辣椒": "chili", "暴击辣椒": "chili", "1": "chili",
    "charm": "charm", "护符": "charm", "闪避护符": "charm", "2": "charm",
    "iron": "iron", "蹄铁": "iron", "反击蹄铁": "iron", "3": "iron",
}
ITEM_TRIGGER_TEXT = {
    "chili": "你嚼了暴击辣椒！",
    "charm": "对方触发了闪避护符！",
    "iron": "对方触发了反击蹄铁！",
}

TASKS = (
    {"id": "suo3", "text": "今日嗦人 3 次", "metric": "suo", "target": 3},
    {"id": "crit1", "text": "今日触发暴击 1 次", "metric": "crit", "target": 1},
    {"id": "suoed3", "text": "今日被嗦 3 次", "metric": "suoed", "target": 3},
)

ACHIEVEMENTS = (
    {"id": "first_suo", "name": "初尝蹄味", "desc": "累计嗦人 1 次", "metric": "suo", "target": 1},
    {"id": "first_suoed", "name": "被嗦新秀", "desc": "累计被嗦 1 次", "metric": "suoed", "target": 1},
    {"id": "crit1", "name": "一鸣惊人", "desc": "触发暴击 1 次", "metric": "crit", "target": 1},
    {"id": "crit10", "name": "暴击达人", "desc": "触发暴击 10 次", "metric": "crit", "target": 10},
    {"id": "dodge10", "name": "风一样的蹄", "desc": "成功闪避 10 次", "metric": "dodge", "target": 10},
    {"id": "counter10", "name": "反手大师", "desc": "成功反击 10 次", "metric": "counter", "target": 10},
    {"id": "suo100", "name": "嗦蹄百夫长", "desc": "累计嗦人 100 次", "metric": "suo", "target": 100},
    {"id": "suoed100", "name": "群宠", "desc": "累计被嗦 100 次", "metric": "suoed", "target": 100},
    {"id": "suoed500", "name": "千锤百炼", "desc": "累计被嗦 500 次", "metric": "suoed", "target": 500},
    {"id": "rich100", "name": "蹄币大户", "desc": "持有 100 蹄币", "metric": "coins", "target": 100},
)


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
        self.shop_command = _clean(name_group.get("shop_command"), DEFAULT_SHOP)
        self.tasks_command = _clean(name_group.get("tasks_command"), DEFAULT_TASKS)
        self.achievements_command = _clean(name_group.get("achievements_command"), DEFAULT_ACHIEVEMENTS)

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
            ("shop_command", self.shop_command),
            ("tasks_command", self.tasks_command),
            ("achievements_command", self.achievements_command),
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
        # 成长系统开启时，按已有历史战绩补发一次成就（只发一次，已解锁的不重复）。
        if self._growth_enabled():
            for group_id, bucket in self.data["grouped"].items():
                if not isinstance(bucket, dict):
                    continue
                for qq in list(bucket.keys()):
                    self._check_achievements(group_id, qq)
        self._save()

    # ---------- 数据 ----------

    def _today_str(self) -> str:
        return time.strftime("%Y-%m-%d")

    def _old_data_dir(self) -> Path:
        return Path(get_astrbot_data_path()) / "plugin_data" / OLD_PLUGIN_ID

    def _load(self) -> dict[str, Any]:
        """读新目录，并把旧 id 目录与 v1.0 老档按「取最大值」合并进来。

        返回 {"grouped": {群号: {QQ: 记录}}, "legacy": {QQ: 记录}, "daily": {群号: {QQ: 每日状态}}}。

        - grouped：新目录优先；旧 id 目录（astrbot_plugin_suosuo）里的同群同人
          按每个计数取最大值、道具取最大值、成就取并集合并，避免改名/升级期间丢数据。
        - legacy：v1.0 的 suo_list.json，只读继承；某个 QQ 第一次在本群出现时取它的数字。
        - daily：每日首嗦与任务进度，按群隔离；兼容 v3 的日期字符串旧格式。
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

    def _bucket(self, group_id: str) -> dict[str, dict[str, Any]]:
        return self.data["grouped"].setdefault(str(group_id or "private"), {})

    def _record(self, group_id: str, qq: str) -> dict[str, Any]:
        """取某人在某群的记录。没有就用 v1.0 的数字作起点。

        原地规范化并保留同一个 dict 对象：调用方拿到引用后再调 _record，
        手里的引用仍然指向 bucket 里的记录，不会变成过期副本。
        """
        bucket = self._bucket(group_id)
        key = str(qq)
        rec = bucket.get(key)
        if rec is None:
            old = self.data["legacy"].get(key) or {}
            rec = _make_record(old)
            bucket[key] = rec
            return rec
        normalized = _make_record(rec)
        rec.clear()
        rec.update(normalized)
        return rec

    def get_record(self, group_id: str, qq: str) -> dict[str, Any]:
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

    # ---------- 每日状态 / 成长 ----------

    def _growth_enabled(self) -> bool:
        return _cfg_bool(_group(self.config, "成长"), "enabled", True)

    def _daily_group(self, group_id: str) -> dict[str, Any]:
        return self.data["daily"].setdefault(str(group_id or "private"), {})

    def _daily_user(self, group_id: str, qq: str) -> dict[str, Any]:
        """取某人在某群的每日状态；兼容 v3 的「群 -> QQ -> 日期字符串」旧格式。"""
        bucket = self._daily_group(group_id)
        key = str(qq)
        raw = bucket.get(key)
        if isinstance(raw, dict):
            user = raw
        else:
            user = {"first": raw if isinstance(raw, str) else ""}
        if not isinstance(user.get("first"), str):
            user["first"] = ""
        if not isinstance(user.get("task_date"), str):
            user["task_date"] = ""
        if not isinstance(user.get("progress"), dict):
            user["progress"] = {}
        if not isinstance(user.get("claimed"), list):
            user["claimed"] = []
        bucket[key] = user
        return user

    def _task_user(self, group_id: str, qq: str, today: str) -> dict[str, Any]:
        user = self._daily_user(group_id, qq)
        if user.get("task_date") != today:
            user["task_date"] = today
            user["progress"] = {}
            user["claimed"] = []
        return user

    def _bump_task(self, group_id: str, qq: str, today: str, **increments: int) -> None:
        changes = {key: _as_int(value) for key, value in increments.items() if _as_int(value) > 0}
        if not changes:
            return
        user = self._task_user(group_id, qq, today)
        progress = user["progress"]
        for key, amount in changes.items():
            progress[key] = _as_int(progress.get(key)) + amount

    def _check_achievements(self, group_id: str, qq: str) -> list[dict[str, Any]]:
        rec = self._record(group_id, qq)
        reward = _cfg_int(_group(self.config, "成长"), "ach_reward", 10)
        unlocked: list[dict[str, Any]] = []
        for ach in ACHIEVEMENTS:
            if ach["id"] in rec["achievements"]:
                continue
            if _as_int(rec.get(ach["metric"])) >= ach["target"]:
                rec["achievements"].append(ach["id"])
                rec["coins"] += reward
                unlocked.append(ach)
        return unlocked

    def _achievement_line(self, unlocked: list[dict[str, Any]]) -> str:
        if not unlocked:
            return ""
        reward = _cfg_int(_group(self.config, "成长"), "ach_reward", 10)
        names = "、".join(ach["name"] for ach in unlocked)
        return f"\n成就解锁：{names}（+{reward} 蹄币/个）"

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
            (self.shop_command, self._shop, True),
            (self.tasks_command, self._tasks, True),
            (self.achievements_command, self._achievements, True),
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
        growth_enabled = self._growth_enabled()
        events_enabled = _cfg_bool(fun, "events_enabled", True)
        fortune_enabled = _cfg_bool(fun, "fortune_enabled", True)
        daily_enabled = _cfg_bool(fun, "daily_first_bonus", True)

        today = self._today_str()
        target_rec = self._record(group_id, target)
        actor_rec = self._record(group_id, actor)

        # 道具先于随机事件判定；优先级：对方护符 > 对方蹄铁 > 自己辣椒 > 随机事件。
        item_used = ""
        item_event = ""
        if growth_enabled:
            if target_rec["items"].get("charm", 0) > 0:
                item_used, item_event = "charm", EVENT_DODGE
            elif target_rec["items"].get("iron", 0) > 0:
                item_used, item_event = "iron", EVENT_COUNTER
            elif actor_rec["items"].get("chili", 0) > 0:
                item_used, item_event = "chili", EVENT_CRIT

        if item_event:
            outcome = item_event
            _consume_item(target_rec if item_used != "chili" else actor_rec, item_used)
        elif events_enabled:
            base_crit = _cfg_int(fun, "crit_rate", 15)
            dodge_rate = _cfg_int(fun, "dodge_rate", 10)
            counter_rate = _cfg_int(fun, "counter_rate", 10)
            crit_rate = base_crit
            if fortune_enabled:
                crit_rate += fortune_for(today, actor)["bonus"]
            outcome = roll_event(crit_rate, dodge_rate, counter_rate, random.random())
        else:
            outcome = EVENT_NORMAL

        actor_suo = actor_crit = actor_suoed = 0
        target_suo = target_suoed = target_dodge = target_counter = 0
        if outcome == EVENT_CRIT:
            target_suoed, actor_suo, actor_crit = 2, 1, 1
        elif outcome == EVENT_DODGE:
            target_dodge = 1
        elif outcome == EVENT_COUNTER:
            target_suo, target_counter, actor_suoed = 1, 1, 1
        else:
            target_suoed, actor_suo = 1, 1

        daily_user = self._daily_user(group_id, actor)
        first_today = daily_user.get("first") != today
        bonus_applied = False
        if daily_enabled and first_today and outcome in (EVENT_NORMAL, EVENT_CRIT):
            target_suoed += 1
            daily_user["first"] = today
            bonus_applied = True

        target_rec["suoed"] += target_suoed
        actor_rec["suo"] += actor_suo
        actor_rec["crit"] += actor_crit
        target_rec["dodge"] += target_dodge
        target_rec["suo"] += target_suo
        target_rec["counter"] += target_counter
        actor_rec["suoed"] += actor_suoed

        unlocked: list[dict[str, Any]] = []
        if growth_enabled:
            if outcome == EVENT_CRIT:
                actor_rec["coins"] += 4
                target_rec["coins"] += 1
            elif outcome == EVENT_DODGE:
                target_rec["coins"] += 1
            elif outcome == EVENT_COUNTER:
                target_rec["coins"] += 2
                actor_rec["coins"] += 1
            else:
                actor_rec["coins"] += 2
                target_rec["coins"] += 1
            if bonus_applied:
                actor_rec["coins"] += 2
            self._bump_task(group_id, actor, today, suo=actor_suo, crit=actor_crit, suoed=actor_suoed)
            self._bump_task(group_id, target, today, suo=target_suo, suoed=target_suoed)
            unlocked.extend(self._check_achievements(group_id, actor))
            unlocked.extend(self._check_achievements(group_id, target))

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
        if item_used:
            chain.append(Comp.Plain(ITEM_TRIGGER_TEXT[item_used] + "\n"))
        chain.append(Comp.At(qq=target))
        chain.append(Comp.Plain(message))
        if bonus_applied:
            chain.append(Comp.Plain(SUO_DAILY_BONUS_TEXT))
        if unlocked:
            chain.append(Comp.Plain(self._achievement_line(unlocked)))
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
        wallet_line = _fill(
            _render(phrases.get("stats_wallet"), "蹄币：{coins}　成就：{achievements}/{total}"),
            coins=rec["coins"], achievements=len(rec["achievements"]),
            total=len(ACHIEVEMENTS), **vals,
        )
        rank_line = f"排行：本群第 {rank} 名被嗦" if rank else ""

        # 多行排版合并成一条 Plain 段——QQ 客户端会把多个 Plain 段渲染成多条消息。
        lines = [
            f"{header}　{title_line}",
            f"{suo_line}　{suoed_line}",
            f"{comment_line}　{rank_line}",
            events_line,
            wallet_line,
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

    async def _shop(self, event: AstrMessageEvent, arg: str = ""):
        """商店：看商品、买道具、看背包。"""
        group_id = _group_id(event)
        actor = str(event.get_sender_id())
        if not self._growth_enabled():
            yield event.plain_result("成长系统已关闭")
            return
        rec = self._record(group_id, actor)
        prefix = self.prefixes[0] if self.prefixes else "."
        text = (arg or "").strip()

        if not text or text in ("列表", "商品", "商店"):
            lines = ["嗦蹄商店", f"你的蹄币：{rec['coins']}"]
            for i, item in enumerate(ITEMS, 1):
                held = rec["items"].get(item["id"], 0)
                lines.append(f"{i}. {item['name']} {item['price']} 蹄币 —— {item['desc']}（持有 {held}）")
            lines.append(f"发送「{prefix}{self.shop_command} 买 辣椒」购买")
            yield event.plain_result("\n".join(lines))
            return

        if text in ("背包", "包", "我的"):
            if not rec["items"]:
                yield event.plain_result("背包空空如也")
                return
            lines = ["我的背包"]
            for item_id, count in rec["items"].items():
                item = ITEMS_BY_ID.get(item_id)
                if item and _as_int(count) > 0:
                    lines.append(f"{item['name']} ×{_as_int(count)}")
            yield event.plain_result("\n".join(lines))
            return

        if text.startswith("买") or text.startswith("购买"):
            name = text[2:].strip() if text.startswith("购买") else text[1:].strip()
            item_id = ITEM_ALIASES.get(name)
            if item_id is None:
                yield event.plain_result(
                    f"没有「{name or '空'}」这个道具，发「{prefix}{self.shop_command}」看看商品"
                )
                return
            item = ITEMS_BY_ID[item_id]
            if rec["coins"] < item["price"]:
                yield event.plain_result(
                    f"蹄币不够：{item['name']} 需要 {item['price']}，你有 {rec['coins']}"
                )
                return
            rec["coins"] -= item["price"]
            rec["items"][item_id] = rec["items"].get(item_id, 0) + 1
            unlocked = self._check_achievements(group_id, actor)
            self._save()
            msg = f"购买成功：{item['name']} ×1（剩 {rec['coins']} 蹄币）"
            msg += self._achievement_line(unlocked)
            yield event.plain_result(msg)
            return

        yield event.plain_result(f"用法：{prefix}{self.shop_command} [买 道具|背包]")

    async def _tasks(self, event: AstrMessageEvent, arg: str = ""):
        """每日任务：查看进度，发送「领」领取已完成奖励。"""
        group_id = _group_id(event)
        actor = str(event.get_sender_id())
        growth = _group(self.config, "成长")
        if not self._growth_enabled():
            yield event.plain_result("成长系统已关闭")
            return
        today = self._today_str()
        user = self._task_user(group_id, actor, today)
        progress = user["progress"]
        claimed = user["claimed"]
        reward = _cfg_int(growth, "task_reward", 5)
        prefix = self.prefixes[0] if self.prefixes else "."
        text = (arg or "").strip()

        if text in ("领", "领取", "领奖"):
            done = [
                task for task in TASKS
                if _as_int(progress.get(task["metric"])) >= task["target"]
                and task["id"] not in claimed
            ]
            if not done:
                yield event.plain_result("没有可领取的任务奖励")
                return
            rec = self._record(group_id, actor)
            gained = reward * len(done)
            for task in done:
                claimed.append(task["id"])
            rec["coins"] += gained
            unlocked = self._check_achievements(group_id, actor)
            self._save()
            msg = f"领取成功：+{gained} 蹄币（共 {len(done)} 个任务）"
            msg += self._achievement_line(unlocked)
            yield event.plain_result(msg)
            return

        rec = self._record(group_id, actor)
        lines = ["今日任务", f"你的蹄币：{rec['coins']}"]
        for task in TASKS:
            value = min(_as_int(progress.get(task["metric"])), task["target"])
            if task["id"] in claimed:
                status = "已领取"
            elif value >= task["target"]:
                status = "可领取"
            else:
                status = f"{value}/{task['target']}"
            lines.append(f"- {task['text']}（{status}）")
        lines.append(f"发送「{prefix}{self.tasks_command} 领」领取奖励")
        yield event.plain_result("\n".join(lines))

    async def _achievements(self, event: AstrMessageEvent, arg: str = ""):
        """成就：查看自己或 @ 的人的解锁进度。"""
        group_id = _group_id(event)
        target = _first_at(event) or str(event.get_sender_id())
        if not self._growth_enabled():
            yield event.plain_result("成长系统已关闭")
            return
        rec = self.get_record(group_id, target)
        lines = [f"嗦蹄成就（{len(rec['achievements'])}/{len(ACHIEVEMENTS)}）"]
        for ach in ACHIEVEMENTS:
            unlocked = ach["id"] in rec["achievements"]
            mark = "✓" if unlocked else "·"
            value = min(_as_int(rec.get(ach["metric"])), ach["target"])
            lines.append(f"{mark} {ach['name']} —— {ach['desc']}（{value}/{ach['target']}）")
        yield event.plain_result("\n".join(lines))

    async def _help(self, event: AstrMessageEvent, arg: str = ""):
        prefix = self.prefixes[0] if self.prefixes else "."
        lines = [
            "嗦蹄子 · 帮助",
            f"{prefix}{self.suo_command} @群友 —— 嗦一口，可能暴击/闪避/反击",
            f"{prefix}{self.stats_command} [@群友] —— 查战绩",
            f"{prefix}{self.board_command} [嗦人|被嗦] —— 看本群排行",
            f"{prefix}{self.fortune_command} [@群友] —— 今日蹄运（影响暴击率）",
        ]
        if self._growth_enabled():
            lines.extend([
                f"{prefix}{self.shop_command} [买 道具|背包] —— 商店与背包",
                f"{prefix}{self.tasks_command} [领] —— 每日任务",
                f"{prefix}{self.achievements_command} [@群友] —— 成就",
            ])
        lines.append(f"{prefix}{self.help_command} —— 这份帮助")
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
    allow_arg=True 的命令（榜/运势/帮助/商店/任务/成就）允许任意文本参数。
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


def _consume_item(rec: dict[str, Any], item_id: str) -> None:
    items = rec.get("items")
    if not isinstance(items, dict):
        return
    count = _as_int(items.get(item_id)) - 1
    if count > 0:
        items[item_id] = count
    else:
        items.pop(item_id, None)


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


def _make_record(raw: Any) -> dict[str, Any]:
    source = raw if isinstance(raw, dict) else {}
    rec: dict[str, Any] = {key: _as_int(source.get(key)) for key in INT_KEYS}
    items_raw = source.get("items")
    items: dict[str, int] = {}
    if isinstance(items_raw, dict):
        for key, value in items_raw.items():
            count = _as_int(value)
            if count > 0:
                items[str(key)] = count
    rec["items"] = items
    ach_raw = source.get("achievements")
    achievements: list[str] = []
    if isinstance(ach_raw, list):
        for item in ach_raw:
            if isinstance(item, str) and item not in achievements:
                achievements.append(item)
    rec["achievements"] = achievements
    return rec


def _merge_grouped(primary: Any, legacy: Any) -> dict[str, dict[str, dict[str, Any]]]:
    """把两份 {群: {QQ: 记录}} 合并：计数取最大值，道具取最大值，成就取并集。"""
    merged: dict[str, dict[str, dict[str, Any]]] = {}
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
                    for key in INT_KEYS:
                        current[key] = max(current[key], incoming[key])
                    for item_id, count in incoming["items"].items():
                        current["items"][item_id] = max(current["items"].get(item_id, 0), count)
                    for ach_id in incoming["achievements"]:
                        if ach_id not in current["achievements"]:
                            current["achievements"].append(ach_id)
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
