"""astrbot_plugin_pony_suo v3.0.0 回归测试。

用 unittest + 极简 astrbot 桩模块，不依赖 AstrBot 运行时。
运行：python -m unittest discover -s tests -v
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
STUB = {"data_path": ""}


def _install_stubs():
    if "astrbot" in sys.modules:
        return

    class AstrBotConfig(dict):
        def save_config(self):
            self.saved = True

    class Star:
        def __init__(self, context):
            self.context = context

    class _Filter:
        class EventMessageType:
            ALL = "ALL"

        def event_message_type(self, *args, **kwargs):
            def deco(fn):
                return fn

            return deco

    class At:
        def __init__(self, qq=None, **kwargs):
            self.qq = qq

        def __repr__(self):
            return f"At({self.qq})"

    class Plain:
        def __init__(self, text=""):
            self.text = text

        def __repr__(self):
            return f"Plain({self.text!r})"

    class Image:
        def __init__(self, url=""):
            self.url = url

        @classmethod
        def fromURL(cls, url):
            return cls(url)

    astrbot = types.ModuleType("astrbot")
    api = types.ModuleType("astrbot.api")
    event = types.ModuleType("astrbot.api.event")
    star = types.ModuleType("astrbot.api.star")
    components = types.ModuleType("astrbot.api.message_components")
    core = types.ModuleType("astrbot.core")
    utils = types.ModuleType("astrbot.core.utils")
    path_mod = types.ModuleType("astrbot.core.utils.astrbot_path")

    api.AstrBotConfig = AstrBotConfig
    api.logger = mock.MagicMock()
    event.AstrMessageEvent = type("AstrMessageEvent", (), {})
    event.filter = _Filter()
    star.Context = type("Context", (), {})
    star.Star = Star
    components.At = At
    components.Plain = Plain
    components.Image = Image
    path_mod.get_astrbot_data_path = lambda: STUB["data_path"]

    astrbot.api = api
    astrbot.core = core
    api.event = event
    api.star = star
    api.message_components = components
    core.utils = utils
    utils.astrbot_path = path_mod

    for name, mod in {
        "astrbot": astrbot,
        "astrbot.api": api,
        "astrbot.api.event": event,
        "astrbot.api.star": star,
        "astrbot.api.message_components": components,
        "astrbot.core": core,
        "astrbot.core.utils": utils,
        "astrbot.core.utils.astrbot_path": path_mod,
    }.items():
        sys.modules[name] = mod


_install_stubs()
_spec = importlib.util.spec_from_file_location("pony_suo_main", ROOT / "main.py")
main = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(main)


class FakeEvent:
    def __init__(self, text="", sender="100", group="200", at=None, chain=None):
        self._text = text
        self._sender = sender
        self._group = group
        self.message_obj = types.SimpleNamespace(message=list(chain or []))
        if at is not None:
            self.message_obj.message.append(main.Comp.At(qq=at))
        self.stopped = False

    def get_message_str(self):
        return self._text

    def get_sender_id(self):
        return self._sender

    def get_group_id(self):
        return self._group

    def stop_event(self):
        self.stopped = True

    def plain_result(self, text):
        return {"type": "plain", "text": text}

    def chain_result(self, chain):
        return {"type": "chain", "chain": list(chain)}


async def _collect(plugin, event):
    out = []
    async for res in plugin.command(event):
        out.append(res)
    return out


def run(plugin, event):
    return asyncio.run(_collect(plugin, event))


def chain_text(result):
    chain = result.get("chain", [])
    return "".join(getattr(c, "text", "") for c in chain)


def make_config(commands=None, fun=None, phrases=None, prefixes=None):
    fun_cfg = {
        "events_enabled": True,
        "daily_first_bonus": False,
        "fortune_enabled": False,
        "crit_rate": 0,
        "dodge_rate": 0,
        "counter_rate": 0,
        "board_size": 5,
    }
    if fun:
        fun_cfg.update(fun)
    command_cfg = {
        "suo_command": "嗦",
        "stats_command": "嗦蹄战绩",
        "board_command": "嗦蹄榜",
        "fortune_command": "嗦蹄运势",
        "help_command": "嗦蹄帮助",
    }
    if commands:
        command_cfg.update(commands)
    phrase_cfg = {"avatar_template": ""}
    if phrases:
        phrase_cfg.update(phrases)
    return main.AstrBotConfig({
        "命令前缀": {"prefix": list(prefixes) if prefixes is not None else ["."]},
        "命令名称": command_cfg,
        "档位": {
            "comment_tiers": [{"min": 0, "text": "评价0"}, {"min": 10, "text": "评价10"}],
            "title_tiers": [{"min": 0, "text": "称号0"}, {"min": 10, "text": "称号10"}],
        },
        "话术": phrase_cfg,
        "娱乐": fun_cfg,
    })


class PonySuoTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        STUB["data_path"] = self._tmp.name
        self.data_root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def new_plugin(self, config=None, setup=None):
        if setup is not None:
            setup(self.data_root)
        return main.PonySuoPlugin(None, config or make_config())

    def records(self, plugin, group="200"):
        return plugin.data["grouped"].get(group, {})

    # ---------- 命令匹配 ----------

    def test_prefix_and_at_triggers(self):
        plugin = self.new_plugin()
        event = FakeEvent(".嗦", sender="100", at="200")
        results = run(plugin, event)
        self.assertEqual(len(results), 1)
        self.assertTrue(event.stopped)
        self.assertIn("被嗦了 1 次", chain_text(results[0]))
        self.assertEqual(self.records(plugin)["200"]["suoed"], 1)
        self.assertEqual(self.records(plugin)["100"]["suo"], 1)

    def test_bare_command_triggers(self):
        plugin = self.new_plugin()
        event = FakeEvent("嗦", sender="100", at="200")
        results = run(plugin, event)
        self.assertEqual(len(results), 1)
        self.assertTrue(event.stopped)

    def test_daily_chat_not_triggered(self):
        plugin = self.new_plugin()
        for text in ("嗦粉", "嗦一口", "嗦螺蛳粉", "今天吃什么", ".嗦粉", ".嗦一口"):
            event = FakeEvent(text, sender="100", at="200")
            results = run(plugin, event)
            self.assertEqual(results, [], f"{text} 不应触发")
            self.assertFalse(event.stopped, f"{text} 不应停事件")

    def test_no_at(self):
        plugin = self.new_plugin()
        results = run(plugin, FakeEvent("嗦", sender="100"))
        self.assertEqual(len(results), 1)
        self.assertIn("需要@一名群友", results[0]["text"])

    def test_self_suo_blocked(self):
        plugin = self.new_plugin()
        results = run(plugin, FakeEvent("嗦", sender="100", at="100"))
        self.assertIn("自己嗦自己", results[0]["text"])
        self.assertEqual(self.records(plugin), {})

    def test_stop_event_on_hit(self):
        plugin = self.new_plugin()
        event = FakeEvent(".嗦蹄战绩", sender="100")
        run(plugin, event)
        self.assertTrue(event.stopped)

    # ---------- 随机事件 ----------

    def _suo_with_rates(self, fun, roll=0.0, sender="100", target="200"):
        plugin = self.new_plugin(make_config(fun=fun))
        with mock.patch.object(main.random, "random", return_value=roll):
            results = run(plugin, FakeEvent("嗦", sender=sender, at=target))
        return plugin, results

    def test_event_normal(self):
        plugin, results = self._suo_with_rates({})
        rec = self.records(plugin)
        self.assertEqual(rec["200"]["suoed"], 1)
        self.assertEqual(rec["100"]["suo"], 1)
        self.assertEqual(rec["100"]["crit"], 0)

    def test_event_crit(self):
        plugin, results = self._suo_with_rates({"crit_rate": 100})
        rec = self.records(plugin)
        self.assertEqual(rec["200"]["suoed"], 2)
        self.assertEqual(rec["100"]["suo"], 1)
        self.assertEqual(rec["100"]["crit"], 1)
        self.assertIn("暴击", chain_text(results[0]))

    def test_event_dodge(self):
        plugin, results = self._suo_with_rates({"dodge_rate": 100})
        rec = self.records(plugin)
        self.assertEqual(rec["200"]["dodge"], 1)
        self.assertEqual(rec["200"]["suoed"], 0)
        self.assertEqual(rec["100"]["suo"], 0)
        self.assertIn("躲开", chain_text(results[0]))

    def test_event_counter(self):
        plugin, results = self._suo_with_rates({"counter_rate": 100})
        rec = self.records(plugin)
        self.assertEqual(rec["200"]["suo"], 1)
        self.assertEqual(rec["200"]["counter"], 1)
        self.assertEqual(rec["100"]["suoed"], 1)
        self.assertEqual(rec["100"]["suo"], 0)
        self.assertIn("反手嗦了你一口", chain_text(results[0]))

    def test_events_disabled_always_normal(self):
        plugin, results = self._suo_with_rates({"events_enabled": False, "crit_rate": 100})
        rec = self.records(plugin)
        self.assertEqual(rec["200"]["suoed"], 1)
        self.assertEqual(rec["100"]["crit"], 0)

    def test_roll_event_boundaries(self):
        self.assertEqual(main.roll_event(20, 10, 10, 0.0), main.EVENT_CRIT)
        self.assertEqual(main.roll_event(20, 10, 10, 0.19), main.EVENT_CRIT)
        self.assertEqual(main.roll_event(20, 10, 10, 0.20), main.EVENT_DODGE)
        self.assertEqual(main.roll_event(20, 10, 10, 0.29), main.EVENT_DODGE)
        self.assertEqual(main.roll_event(20, 10, 10, 0.30), main.EVENT_COUNTER)
        self.assertEqual(main.roll_event(20, 10, 10, 0.39), main.EVENT_COUNTER)
        self.assertEqual(main.roll_event(20, 10, 10, 0.40), main.EVENT_NORMAL)
        self.assertEqual(main.roll_event(100, 100, 100, 0.99), main.EVENT_COUNTER)  # 压缩后各 33.3%

    # ---------- 每日首嗦 ----------

    def test_daily_first_bonus(self):
        plugin = self.new_plugin(make_config(fun={"daily_first_bonus": True}))
        first = run(plugin, FakeEvent("嗦", sender="100", at="200"))
        self.assertEqual(self.records(plugin)["200"]["suoed"], 2)
        self.assertIn("被嗦了 2 次", chain_text(first[0]))
        self.assertIn("今日首嗦加成", chain_text(first[0]))
        run(plugin, FakeEvent("嗦", sender="100", at="300"))
        self.assertEqual(self.records(plugin)["300"]["suoed"], 1)

    def test_daily_bonus_resets_next_day(self):
        plugin = self.new_plugin(make_config(fun={"daily_first_bonus": True}))
        plugin._today_str = lambda: "2026-12-20"
        run(plugin, FakeEvent("嗦", sender="100", at="200"))
        run(plugin, FakeEvent("嗦", sender="100", at="200"))
        self.assertEqual(self.records(plugin)["200"]["suoed"], 3)
        plugin._today_str = lambda: "2026-12-21"
        run(plugin, FakeEvent("嗦", sender="100", at="200"))
        self.assertEqual(self.records(plugin)["200"]["suoed"], 5)

    def test_dodge_does_not_consume_daily_bonus(self):
        plugin = self.new_plugin(
            make_config(fun={"daily_first_bonus": True, "dodge_rate": 100})
        )
        run(plugin, FakeEvent("嗦", sender="100", at="200"))
        self.assertEqual(self.records(plugin)["200"]["dodge"], 1)
        self.assertEqual(self.records(plugin)["200"]["suoed"], 0)
        # 关掉闪避，下一次成功嗦人应该拿到首嗦加成
        plugin.config["娱乐"]["dodge_rate"] = 0
        run(plugin, FakeEvent("嗦", sender="100", at="200"))
        self.assertEqual(self.records(plugin)["200"]["suoed"], 2)

    # ---------- 今日蹄运 ----------

    def test_fortune_deterministic(self):
        a = main.fortune_for("2026-12-20", "123")
        b = main.fortune_for("2026-12-20", "123")
        self.assertIs(a, b)
        self.assertIn(a["name"], {l["name"] for l in main.FORTUNE_LEVELS})

    def test_fortune_command(self):
        plugin = self.new_plugin()
        results = run(plugin, FakeEvent("嗦蹄运势", sender="100"))
        text = chain_text(results[0])
        self.assertIn("今日蹄运：", text)
        self.assertIn("今日暴击率：", text)
        self.assertNotIn("{", text)

    def test_fortune_at_target(self):
        plugin = self.new_plugin()
        results = run(plugin, FakeEvent("嗦蹄运势", sender="100", at="200"))
        text = chain_text(results[0])
        self.assertIn("今日蹄运：", text)

    def test_fortune_affects_crit_rate(self):
        # 找一个今天大吉的 QQ（+15）
        lucky = next(
            qq for qq in range(1, 5000)
            if main.fortune_for("2026-12-20", str(qq))["name"] == "大吉"
        )
        plugin = self.new_plugin(
            make_config(fun={"fortune_enabled": True, "crit_rate": 0})
        )
        plugin._today_str = lambda: "2026-12-20"
        with mock.patch.object(main.random, "random", return_value=0.10):
            run(plugin, FakeEvent("嗦", sender=str(lucky), at="999"))
        self.assertEqual(self.records(plugin)["999"]["suoed"], 2)
        self.assertEqual(self.records(plugin)[str(lucky)]["crit"], 1)

    # ---------- 排行榜 ----------

    def _seed(self, plugin, group, records):
        plugin.data["grouped"][group] = {
            qq: main._make_record(rec) for qq, rec in records.items()
        }

    def test_board_default_suoed(self):
        plugin = self.new_plugin()
        self._seed(plugin, "200", {"1": {"suoed": 5}, "2": {"suoed": 9}, "3": {"suo": 7}})
        self._seed(plugin, "300", {"9": {"suoed": 99}})
        results = run(plugin, FakeEvent("嗦蹄榜", sender="1"))
        text = chain_text(results[0])
        self.assertIn("被嗦榜", text)
        ats = [c.qq for c in results[0]["chain"] if isinstance(c, main.Comp.At)]
        self.assertEqual(ats, ["2", "1"])  # 9 次的在前
        self.assertNotIn("99", text)
        self.assertIn("你的名次：第 2 名（5 次）", text)

    def test_board_suo_mode(self):
        plugin = self.new_plugin()
        self._seed(plugin, "200", {"1": {"suoed": 5}, "2": {"suo": 9}})
        results = run(plugin, FakeEvent("嗦蹄榜 嗦人", sender="1"))
        text = chain_text(results[0])
        self.assertIn("嗦人榜", text)
        self.assertIn("9 次", text)

    def test_board_size_and_empty(self):
        plugin = self.new_plugin(make_config(fun={"board_size": 1}))
        self._seed(plugin, "200", {"1": {"suoed": 5}, "2": {"suoed": 9}})
        results = run(plugin, FakeEvent("嗦蹄榜", sender="1"))
        ats = [c.qq for c in results[0]["chain"] if isinstance(c, main.Comp.At)]
        self.assertEqual(ats, ["2"])
        self.assertIn("9 次", chain_text(results[0]))

        empty = self.new_plugin()
        results = run(empty, FakeEvent("嗦蹄榜", sender="1"))
        self.assertIn("还没有人嗦过蹄子", results[0]["text"])

    # ---------- 战绩 ----------

    def test_stats_self_and_other(self):
        plugin = self.new_plugin()
        self._seed(plugin, "200", {"100": {"suo": 3, "suoed": 9}, "200": {"suo": 12, "suoed": 12}})
        own = run(plugin, FakeEvent("嗦蹄战绩", sender="100"))
        text = chain_text(own[0])
        self.assertIn("嗦人：3 次", text)
        self.assertIn("被嗦：9 次", text)
        self.assertIn("排行：本群第 2 名被嗦", text)
        self.assertIn("暴击：0 次", text)
        self.assertNotIn("{", text)

        other = run(plugin, FakeEvent("嗦蹄战绩", sender="100", at="200"))
        text = chain_text(other[0])
        self.assertIn("嗦人：12 次", text)
        self.assertIn("称号：称号10", text)
        self.assertIn("排行：本群第 1 名被嗦", text)

    def test_stats_rank_tie(self):
        plugin = self.new_plugin()
        self._seed(plugin, "200", {"1": {"suoed": 9}, "2": {"suoed": 5}, "3": {"suoed": 5}})
        self.assertEqual(plugin._rank_in_group("200", 9), 1)
        self.assertEqual(plugin._rank_in_group("200", 5), 2)
        self.assertEqual(plugin._rank_in_group("200", 0), 4)

    def test_group_isolation(self):
        plugin = self.new_plugin()
        run(plugin, FakeEvent("嗦", sender="100", group="200", at="300"))
        run(plugin, FakeEvent("嗦", sender="100", group="300", at="300"))
        self.assertEqual(self.records(plugin, "200")["300"]["suoed"], 1)
        self.assertEqual(self.records(plugin, "300")["300"]["suoed"], 1)

    # ---------- 配置 ----------

    def test_custom_command_names(self):
        plugin = self.new_plugin(
            make_config(commands={"suo_command": "啃", "stats_command": "啃战绩"})
        )
        self.assertEqual(len(run(plugin, FakeEvent(".啃", sender="100", at="200"))), 1)
        self.assertEqual(run(plugin, FakeEvent(".嗦", sender="100", at="200")), [])
        self.assertEqual(len(run(plugin, FakeEvent("啃战绩", sender="100"))), 1)

    def test_empty_command_falls_back(self):
        plugin = self.new_plugin(
            make_config(commands={"suo_command": "  ", "stats_command": ""})
        )
        self.assertEqual(plugin.suo_command, "嗦")
        self.assertEqual(plugin.stats_command, "嗦蹄战绩")

    def test_typo_corrected_and_saved(self):
        config = make_config(commands={"stats_command": "嗦啼战绩"})
        plugin = self.new_plugin(config)
        self.assertEqual(plugin.stats_command, "嗦蹄战绩")
        self.assertTrue(getattr(config, "saved", False))
        self.assertEqual(config["命令名称"]["stats_command"], "嗦蹄战绩")
        self.assertEqual(len(run(plugin, FakeEvent(".嗦蹄战绩", sender="100"))), 1)

    def test_empty_prefixes_fallback(self):
        plugin = self.new_plugin(make_config(prefixes=["", "  "]))
        self.assertEqual(plugin.prefixes, ["."])

    def test_avatar_protocol_checked(self):
        plugin = self.new_plugin(make_config(phrases={"avatar_template": "ftp://x/{qq}"}))
        results = run(plugin, FakeEvent("嗦", sender="100", at="200"))
        chain = results[0]["chain"]
        self.assertFalse(any(isinstance(c, main.Comp.Image) for c in chain))

        plugin = self.new_plugin(make_config(phrases={"avatar_template": "https://x/{qq}"}))
        results = run(plugin, FakeEvent("嗦", sender="100", at="200"))
        chain = results[0]["chain"]
        self.assertTrue(any(isinstance(c, main.Comp.Image) for c in chain))

    # ---------- 数据迁移 ----------

    def test_migration_merges_old_grouped_by_max(self):
        def setup(root):
            old = root / "plugin_data" / "astrbot_plugin_suosuo"
            new = root / "plugin_data" / "astrbot_plugin_pony_suo"
            old.mkdir(parents=True)
            new.mkdir(parents=True)
            (old / "suo_list_by_group.json").write_text(
                json.dumps({"200": {"100": {"suo": 2, "suoed": 9}, "300": {"suo": 1, "suoed": 1}}}),
                encoding="utf-8",
            )
            (new / "suo_list_by_group.json").write_text(
                json.dumps({"200": {"100": {"suo": 4, "suoed": 3}}}),
                encoding="utf-8",
            )

        plugin = self.new_plugin(setup=setup)
        rec = self.records(plugin)
        self.assertEqual(rec["100"]["suo"], 4)
        self.assertEqual(rec["100"]["suoed"], 9)
        self.assertEqual(rec["300"]["suo"], 1)
        new_file = self.data_root / "plugin_data" / "astrbot_plugin_pony_suo" / "suo_list_by_group.json"
        saved = json.loads(new_file.read_text(encoding="utf-8"))
        self.assertEqual(saved["200"]["100"]["suoed"], 9)

    def test_migration_inherits_legacy_v1(self):
        def setup(root):
            old = root / "plugin_data" / "astrbot_plugin_suosuo"
            old.mkdir(parents=True)
            (old / "suo_list.json").write_text(
                json.dumps({"888": {"suo": 3, "suoed": 4}}), encoding="utf-8"
            )

        plugin = self.new_plugin(setup=setup)
        self.assertEqual(plugin.get_record("200", "888")["suo"], 3)
        self.assertEqual(plugin.get_record("200", "888")["suoed"], 4)
        self.assertEqual(plugin.get_record("200", "888")["crit"], 0)
        # 老档原样保留
        legacy = self.data_root / "plugin_data" / "astrbot_plugin_suosuo" / "suo_list.json"
        self.assertTrue(legacy.exists())

    def test_legacy_from_new_dir(self):
        def setup(root):
            new = root / "plugin_data" / "astrbot_plugin_pony_suo"
            new.mkdir(parents=True)
            (new / "suo_list.json").write_text(
                json.dumps({"777": {"suo": 5, "suoed": 6}}), encoding="utf-8"
            )

        plugin = self.new_plugin(setup=setup)
        self.assertEqual(plugin.get_record("200", "777")["suoed"], 6)

    def test_saves_daily_state_file(self):
        plugin = self.new_plugin(make_config(fun={"daily_first_bonus": True}))
        run(plugin, FakeEvent("嗦", sender="100", at="200"))
        daily_file = self.data_root / "plugin_data" / "astrbot_plugin_pony_suo" / "daily_state.json"
        self.assertTrue(daily_file.exists())
        payload = json.loads(daily_file.read_text(encoding="utf-8"))
        self.assertIn("200", payload)
        self.assertIn("100", payload["200"])

    # ---------- 帮助 ----------

    def test_help_lists_commands(self):
        plugin = self.new_plugin()
        results = run(plugin, FakeEvent("嗦蹄帮助", sender="100"))
        text = results[0]["text"]
        for cmd in ("嗦", "嗦蹄战绩", "嗦蹄榜", "嗦蹄运势", "嗦蹄帮助"):
            self.assertIn(cmd, text)


if __name__ == "__main__":
    unittest.main()
