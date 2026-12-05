"""班务时刻插件第一阶段核心功能的单元测试。

运行方式（在 Class Widgets 根目录下，使用 CW 的虚拟环境）：
    .venv/Scripts/python.exe plugins/cw-class-moments/tests/test_core.py

测试均为安全的模拟测试：
- 睡眠/关机命令通过 mock 拦截，不会真实执行；
- 弹窗测试使用 Qt offscreen 平台，不会出现真实窗口；
- 音频不在此文件中测试（见 test_audio.py）。
"""
import importlib
import json
import os
import sys
import tempfile
import time as time_mod
import traceback
from datetime import datetime, timedelta
from pathlib import Path

# 允许以 "plugins.cw-class-moments.xxx" 的方式导入插件模块（与 CW 加载器的导入方式一致）
CW_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(CW_ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PLUGIN_PKG = "plugins.cw-class-moments"

RESULTS = []


def run_test(func):
    """极简测试运行器：逐个执行测试函数并汇总结果"""
    try:
        func()
    except AssertionError:
        RESULTS.append((func.__name__, "FAIL", traceback.format_exc(limit=3)))
    except Exception as e:
        RESULTS.append((func.__name__, "ERROR", f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=3)}"))
    else:
        RESULTS.append((func.__name__, "PASS", ""))
    return func


def make_temp_plugin_dir():
    return tempfile.TemporaryDirectory(prefix="cwcm-test-")


class FakeClock:
    """可手动推进的时钟，替代 datetime.now"""

    def __init__(self, start: datetime):
        self.now = start

    def __call__(self) -> datetime:
        return self.now


# ============ 配置模块 ============
@run_test
def test_config_creates_default_when_missing():
    config_mod = importlib.import_module(f"{PLUGIN_PKG}.core.config")
    with make_temp_plugin_dir() as d:
        cfg = config_mod.PluginConfig(d)
        assert Path(d, "config.json").exists(), "首次启动应生成 config.json"
        assert cfg.values["countdown_seconds"] == 20
        assert cfg.values["nap_enabled"] is False, "默认不应启用任何任务"
        assert cfg.values["nap_time"] == "12:30"


@run_test
def test_config_rejects_invalid_values():
    config_mod = importlib.import_module(f"{PLUGIN_PKG}.core.config")
    with make_temp_plugin_dir() as d:
        bad = {
            "countdown_seconds": 19,  # 低于下限
            "nap_time": "9:5",  # 非严格 HH:MM
            "restore_volume_time": 1234,  # 非字符串
            "shutdown_time": "25:00",  # 小时越界
            "nap_enabled": "yes",  # 非布尔
            "restore_volume_enabled": True,
            "shutdown_enabled": False,
        }
        Path(d, "config.json").write_text(json.dumps(bad), encoding="utf-8")
        cfg = config_mod.PluginConfig(d)
        assert cfg.values["countdown_seconds"] == 20
        assert cfg.values["nap_time"] == "12:30"
        assert cfg.values["restore_volume_time"] == "14:00"
        assert cfg.values["shutdown_time"] == "21:30"
        assert cfg.values["nap_enabled"] is False
        assert cfg.values["restore_volume_enabled"] is True, "合法的值应保留"


@run_test
def test_config_fills_missing_keys_and_keeps_unknown():
    config_mod = importlib.import_module(f"{PLUGIN_PKG}.core.config")
    with make_temp_plugin_dir() as d:
        Path(d, "config.json").write_text(
            json.dumps({"custom_key": 1, "shutdown_time": "17:00"}), encoding="utf-8"
        )
        cfg = config_mod.PluginConfig(d)
        assert cfg.values["custom_key"] == 1, "无法识别的键应原样保留"
        assert cfg.values["shutdown_time"] == "17:00"
        assert cfg.values["countdown_seconds"] == 20, "缺失的键应补默认值"


@run_test
def test_config_corrupt_file_falls_back_to_defaults():
    config_mod = importlib.import_module(f"{PLUGIN_PKG}.core.config")
    with make_temp_plugin_dir() as d:
        Path(d, "config.json").write_text("{not json", encoding="utf-8")
        cfg = config_mod.PluginConfig(d)
        assert cfg.values["countdown_seconds"] == 20


@run_test
def test_run_state_marks_and_prunes():
    config_mod = importlib.import_module(f"{PLUGIN_PKG}.core.config")
    with make_temp_plugin_dir() as d:
        state = config_mod.RunState(d)
        assert state.has_run_today("nap", "2026-12-05") is False
        state.mark_run("nap", "2026-12-05")
        assert state.has_run_today("nap", "2026-12-05") is True
        # 重启后（重新读取文件）记录仍在
        state2 = config_mod.RunState(d)
        assert state2.has_run_today("nap", "2026-12-05") is True
        # 第二天：旧记录被清理
        state2.mark_run("shutdown", "2026-12-06")
        assert state2.has_run_today("nap", "2026-12-05") is False
        assert state2.has_run_today("shutdown", "2026-12-06") is True


# ============ 调度模块 ============
def make_scheduler(config_mod, scheduler_mod, directory, clock, grace=None):
    state = config_mod.RunState(directory)
    kwargs = {"now": clock}
    if grace is not None:
        kwargs["grace"] = timedelta(minutes=grace)
    return scheduler_mod.DailyScheduler(state, **kwargs)


@run_test
def test_scheduler_fires_once_within_window():
    config_mod = importlib.import_module(f"{PLUGIN_PKG}.core.config")
    scheduler_mod = importlib.import_module(f"{PLUGIN_PKG}.core.scheduler")
    with make_temp_plugin_dir() as d:
        clock = FakeClock(datetime(2026, 12, 5, 12, 29, 0))
        sched = make_scheduler(config_mod, scheduler_mod, d, clock)
        fired = []
        sched.set_tasks([scheduler_mod.ScheduledTask(
            "nap", "午休睡眠", __import__("datetime").time(12, 30), lambda: fired.append(1))])

        sched.check()
        assert not fired, "到点前不应触发"
        clock.now = datetime(2026, 12, 5, 12, 30, 10)
        sched.check()
        assert len(fired) == 1, "到点后应触发一次"
        clock.now = datetime(2026, 12, 5, 12, 32, 0)
        sched.check()
        clock.now = datetime(2026, 12, 5, 12, 34, 59)
        sched.check()
        assert len(fired) == 1, "同一天不得重复触发"


@run_test
def test_scheduler_ignores_missed_tasks_beyond_grace():
    config_mod = importlib.import_module(f"{PLUGIN_PKG}.core.config")
    scheduler_mod = importlib.import_module(f"{PLUGIN_PKG}.core.scheduler")
    with make_temp_plugin_dir() as d:
        clock = FakeClock(datetime(2026, 12, 5, 18, 0, 0))  # 远晚于触发时间
        sched = make_scheduler(config_mod, scheduler_mod, d, clock)
        fired = []
        sched.set_tasks([scheduler_mod.ScheduledTask(
            "shutdown", "关机", __import__("datetime").time(12, 30), lambda: fired.append(1))])
        sched.check()
        assert not fired, "超过补执行窗口后不应触发"


@run_test
def test_scheduler_fires_again_next_day():
    config_mod = importlib.import_module(f"{PLUGIN_PKG}.core.config")
    scheduler_mod = importlib.import_module(f"{PLUGIN_PKG}.core.scheduler")
    with make_temp_plugin_dir() as d:
        clock = FakeClock(datetime(2026, 12, 5, 12, 30, 5))
        sched = make_scheduler(config_mod, scheduler_mod, d, clock)
        fired = []
        sched.set_tasks([scheduler_mod.ScheduledTask(
            "nap", "午休睡眠", __import__("datetime").time(12, 30), lambda: fired.append(1))])
        sched.check()
        clock.now = datetime(2026, 12, 6, 12, 30, 5)
        sched.check()
        assert len(fired) == 2, "第二天应重新触发"


@run_test
def test_scheduler_no_refire_after_restart_same_day():
    """模拟 CW 重启：新建调度器（重新读取执行记录）后同一天不得重复触发"""
    config_mod = importlib.import_module(f"{PLUGIN_PKG}.core.config")
    scheduler_mod = importlib.import_module(f"{PLUGIN_PKG}.core.scheduler")
    with make_temp_plugin_dir() as d:
        clock = FakeClock(datetime(2026, 12, 5, 12, 31, 0))
        sched = make_scheduler(config_mod, scheduler_mod, d, clock)
        fired = []
        sched.set_tasks([scheduler_mod.ScheduledTask(
            "nap", "午休睡眠", __import__("datetime").time(12, 30), lambda: fired.append(1))])
        sched.check()
        assert len(fired) == 1

        restarted = make_scheduler(config_mod, scheduler_mod, d, clock)  # CW 重启后的新实例
        restarted.set_tasks([scheduler_mod.ScheduledTask(
            "nap", "午休睡眠", __import__("datetime").time(12, 30), lambda: fired.append(1))])
        restarted.check()
        clock.now = datetime(2026, 12, 5, 12, 34, 0)
        restarted.check()
        assert len(fired) == 1, "重启后同一天不得重复触发"


@run_test
def test_scheduler_catches_up_short_sleep():
    """电脑休眠几分钟（时钟停走）后唤醒：补执行窗口内应触发一次"""
    config_mod = importlib.import_module(f"{PLUGIN_PKG}.core.config")
    scheduler_mod = importlib.import_module(f"{PLUGIN_PKG}.core.scheduler")
    with make_temp_plugin_dir() as d:
        clock = FakeClock(datetime(2026, 12, 5, 12, 28, 0))
        sched = make_scheduler(config_mod, scheduler_mod, d, clock)
        fired = []
        sched.set_tasks([scheduler_mod.ScheduledTask(
            "nap", "午休睡眠", __import__("datetime").time(12, 30), lambda: fired.append(1))])
        clock.now = datetime(2026, 12, 5, 12, 33, 0)  # 休眠 5 分钟后唤醒
        sched.check()
        assert len(fired) == 1, "补执行窗口内应触发"
        clock.now = datetime(2026, 12, 5, 12, 34, 30)
        sched.check()
        assert len(fired) == 1, "且只触发一次"


@run_test
def test_scheduler_task_error_does_not_break_others():
    config_mod = importlib.import_module(f"{PLUGIN_PKG}.core.config")
    scheduler_mod = importlib.import_module(f"{PLUGIN_PKG}.core.scheduler")
    with make_temp_plugin_dir() as d:
        clock = FakeClock(datetime(2026, 12, 5, 12, 30, 5))
        sched = make_scheduler(config_mod, scheduler_mod, d, clock)
        fired = []

        def boom():
            raise RuntimeError("boom")

        sched.set_tasks([
            scheduler_mod.ScheduledTask("nap", "会出错的任务", __import__("datetime").time(12, 30), boom),
            scheduler_mod.ScheduledTask(
                "restore_volume", "正常任务", __import__("datetime").time(12, 30), lambda: fired.append(1)),
        ])
        sched.check()  # 不应抛出异常
        assert len(fired) == 1, "单个任务出错不应影响其他任务"


# ============ 电源命令（mock，不真实执行） ============
@run_test
def test_power_commands_are_safe_and_correct():
    power_mod = importlib.import_module(f"{PLUGIN_PKG}.core.power")
    calls = []
    original = power_mod.subprocess.run
    power_mod.subprocess.run = lambda cmd, check: calls.append((tuple(cmd), check))
    try:
        power_mod.execute_sleep()
        power_mod.execute_shutdown()
        deadline = time_mod.time() + 2
        while len(calls) < 2 and time_mod.time() < deadline:
            time_mod.sleep(0.02)
    finally:
        power_mod.subprocess.run = original
    assert len(calls) == 2, f"应恰好拦截到 2 次命令调用，实际 {len(calls)}"
    assert calls[0] == (("rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"), True)
    assert calls[1] == (("shutdown", "/s", "/t", "0"), True)


# ============ 倒计时弹窗状态机（offscreen，不显示真实窗口） ============
class QtEnv:
    """懒加载的 Qt 测试环境（仅倒计时测试需要）"""

    _app = None

    @classmethod
    def app(cls):
        if cls._app is None:
            from PyQt5.QtWidgets import QApplication

            cls._app = QApplication.instance() or QApplication([])
        return cls._app


@run_test
def test_countdown_runs_to_completion():
    countdown_mod = importlib.import_module(f"{PLUGIN_PKG}.core.countdown")
    QtEnv.app()
    pre, done, finished = [], [], []
    action = countdown_mod.CountdownAction(
        title="午休时间到了",
        content_template="电脑将在 {seconds} 秒后进入睡眠模式",
        countdown_seconds=3,
        pre_action=lambda: pre.append(1),
        execute_action=lambda: done.append(1),
    )
    action.finished.connect(lambda: finished.append(1))
    action.start()
    assert pre == [1], "开始前应执行前置操作（静音）"
    assert action._dialog is not None and action._dialog.isVisible(), "应显示弹窗"
    for _ in range(3):
        action._on_countdown_tick()
    assert done == [1], "倒计时结束后应执行动作"
    assert action.is_finished()
    assert finished == [1]
    assert action._dialog is None, "结束后弹窗应销毁"


@run_test
def test_countdown_content_updates_each_tick():
    countdown_mod = importlib.import_module(f"{PLUGIN_PKG}.core.countdown")
    QtEnv.app()
    action = countdown_mod.CountdownAction("自动关机", "电脑将在 {seconds} 秒后关机", 20)
    action.start()
    action._on_countdown_tick()
    assert action._remaining == 19
    assert "19" in action._dialog.contentLabel.text(), "弹窗内容应每秒更新"
    action.abort()


@run_test
def test_countdown_cancel_does_not_execute():
    countdown_mod = importlib.import_module(f"{PLUGIN_PKG}.core.countdown")
    QtEnv.app()
    done, finished = [], []
    action = countdown_mod.CountdownAction("自动关机", "电脑将在 {seconds} 秒后关机", 20,
                                           execute_action=lambda: done.append(1))
    action.finished.connect(lambda: finished.append(1))
    action.start()
    # 通过真实按钮点击验证完整的信号连接（clicked 信号会附带 checked 参数）
    action._dialog.cancelButton.click()
    assert done == [], "取消后不应执行动作"
    assert action.is_finished()
    assert finished == [1]


@run_test
def test_countdown_restarts_after_delay():
    countdown_mod = importlib.import_module(f"{PLUGIN_PKG}.core.countdown")
    QtEnv.app()
    pre, done = [], []
    action = countdown_mod.CountdownAction("自动关机", "电脑将在 {seconds} 秒后关机", 20,
                                           pre_action=lambda: pre.append(1),
                                           execute_action=lambda: done.append(1))
    action.start()
    action._on_countdown_tick()  # 剩余 19
    # 通过真实按钮点击验证完整的信号连接（此前曾因 clicked 附带参数导致槽报错）
    action._dialog.yesButton.click()
    assert action.is_delaying(), "点击延迟后应进入等待状态"
    assert action._delay_timer.isActive(), "应有延迟计时器在等待"
    action._on_delay_ended()
    assert action._remaining == 20, "延迟结束后应重置倒计时秒数"
    assert len(pre) == 2, "延迟结束后应再次执行前置操作（与原程序一致）"
    assert action._dialog is not None, "应重新弹出弹窗"
    assert done == [], "延迟期间不应执行动作"
    action.abort()


@run_test
def test_countdown_reject_keeps_counting():
    """Esc/关闭窗口后应重新弹出并从剩余秒数继续倒计时"""
    countdown_mod = importlib.import_module(f"{PLUGIN_PKG}.core.countdown")
    QtEnv.app()
    done = []
    action = countdown_mod.CountdownAction("自动关机", "电脑将在 {seconds} 秒后关机", 20,
                                           execute_action=lambda: done.append(1))
    action.start()
    action._on_countdown_tick()  # 剩余 19
    old_dialog = action._dialog
    old_dialog.reject()  # 模拟用户按 Esc
    assert action._dialog is not None and action._dialog is not old_dialog, "应弹出新弹窗继续倒计时"
    assert action._remaining == 19, "应从剩余秒数继续"
    assert old_dialog not in [action._dialog], "旧弹窗应被销毁"
    action._on_countdown_tick()
    assert action._remaining == 18
    action.abort()
    assert done == []


@run_test
def test_countdown_abort_stops_everything():
    countdown_mod = importlib.import_module(f"{PLUGIN_PKG}.core.countdown")
    QtEnv.app()
    done, finished = [], []
    action = countdown_mod.CountdownAction("自动关机", "电脑将在 {seconds} 秒后关机", 20,
                                           execute_action=lambda: done.append(1))
    action.finished.connect(lambda: finished.append(1))
    action.start()
    action.abort()
    assert action.is_finished()
    assert done == [] and finished == [1]
    assert not action._countdown_timer.isActive()
    assert not action._delay_timer.isActive()


# ============ 插件入口（模拟 CW 加载方式实例化） ============
@run_test
def test_plugin_lifecycle_and_config_wiring():
    main_mod = importlib.import_module(f"{PLUGIN_PKG}.main")
    plugin_dir = str(Path(__file__).resolve().parents[1])
    with make_temp_plugin_dir() as d:
        contexts = {"PLUGIN_PATH": d}
        plugin = main_mod.Plugin(contexts, method=None)
        plugin.execute()
        assert plugin._heartbeat is not None and plugin._heartbeat.isActive()
        assert Path(d, "config.json").exists(), "启动后应生成默认配置"

        before = plugin._heartbeat  # CW 重新初始化会再次调用 execute，必须幂等
        plugin.execute()
        assert plugin._heartbeat is before, "重复调用 execute() 不得重复启动调度"

        plugin.stop()
        assert plugin._heartbeat is None


@run_test
def test_plugin_schedules_only_enabled_tasks():
    config_mod = importlib.import_module(f"{PLUGIN_PKG}.core.config")
    main_mod = importlib.import_module(f"{PLUGIN_PKG}.main")
    with make_temp_plugin_dir() as d:
        Path(d, "config.json").write_text(json.dumps({
            "nap_enabled": True, "nap_time": "12:30",
            "restore_volume_enabled": False, "restore_volume_time": "14:00",
            "shutdown_enabled": True, "shutdown_time": "21:30",
            "countdown_seconds": 45,
        }), encoding="utf-8")
        plugin = main_mod.Plugin({"PLUGIN_PATH": d}, method=None)
        plugin._apply_config()
        tasks = plugin._scheduler._tasks
        assert [t.key for t in tasks] == ["nap", "shutdown"], "只应排定已启用的任务"
        assert (tasks[0].time.hour, tasks[0].time.minute) == (12, 30)
        assert (tasks[1].time.hour, tasks[1].time.minute) == (21, 30)


def main():
    print(f"运行测试：{len(RESULTS)} 个")
    failed = 0
    for name, status, detail in RESULTS:
        mark = {"PASS": "✓", "FAIL": "✗", "ERROR": "!"}[status]
        print(f"  [{mark}] {status:<5} {name}")
        if status != "PASS":
            failed += 1
            for line in detail.strip().splitlines():
                print(f"        {line}")
    print(f"结果：{len(RESULTS) - failed} 通过，{failed} 失败/出错")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
