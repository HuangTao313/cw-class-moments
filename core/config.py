"""插件配置与任务执行记录的读写。

本模块只负责持久化（读取、校验、保存），不包含定时调度逻辑。
后续接入 CW 插件设置页面时，设置页面只需读写这里的配置项。
"""
import json
import tempfile
from contextlib import suppress
from datetime import datetime, time
from pathlib import Path
from typing import Any, Dict, NamedTuple

from loguru import logger

from . import LOG_TAG

CONFIG_FILENAME = "config.json"
RUN_STATE_FILENAME = "run_state.json"

# 倒计时秒数沿用原程序 config.json 的默认值和合法范围
DEFAULT_COUNTDOWN_SECONDS = 20
MIN_COUNTDOWN_SECONDS = 20
MAX_COUNTDOWN_SECONDS = 60


class TaskSpec(NamedTuple):
    """定时任务的定义：任务代号、显示名称，以及对应的两项配置"""

    key: str  # 任务代号，同时用作执行记录中的键
    label: str
    time_key: str  # 配置项：触发时间，格式 "HH:MM"（24 小时制）
    enabled_key: str  # 配置项：是否启用


TASK_SPECS = (
    TaskSpec("nap", "午休睡眠", "nap_time", "nap_enabled"),
    TaskSpec("restore_volume", "午休后恢复音量", "restore_volume_time", "restore_volume_enabled"),
    TaskSpec("shutdown", "晚上放学关机", "shutdown_time", "shutdown_enabled"),
)

# 原程序的触发时间配置在 Windows 任务计划程序中，代码里没有默认值，以下仅为占位默认时间。
# 默认不启用任何任务，避免占位时间导致意外的睡眠或关机。
DEFAULT_TIMES = {"nap": "12:30", "restore_volume": "14:00", "shutdown": "21:30"}

_TIME_KEYS = frozenset(spec.time_key for spec in TASK_SPECS)
_ENABLED_KEYS = frozenset(spec.enabled_key for spec in TASK_SPECS)


def _default_config() -> Dict[str, Any]:
    """默认配置；键的顺序即写入 config.json 的顺序"""
    config: Dict[str, Any] = {}
    for spec in TASK_SPECS:
        config[spec.enabled_key] = False
        config[spec.time_key] = DEFAULT_TIMES[spec.key]
    config["countdown_seconds"] = DEFAULT_COUNTDOWN_SECONDS
    return config


def _is_valid_time(value: str) -> bool:
    """时间格式必须严格为 "HH:MM"（两位小时和分钟）。

    strptime 会宽松解析 "9:5" 之类的值，而调度使用的 time.fromisoformat（Python 3.8）
    只接受严格两位格式，因此这里额外做一次格式化回查，避免放行无法解析的值。
    """
    try:
        parsed = datetime.strptime(value, "%H:%M")
    except ValueError:
        return False
    return parsed.strftime("%H:%M") == value


def _validate(key: str, value: Any, default: Any) -> Any:
    """校验单个配置项，非法值回退为默认值（原程序静默回退，这里额外记录日志）"""
    if key == "countdown_seconds":
        is_int = isinstance(value, int) and not isinstance(value, bool)
        if is_int and MIN_COUNTDOWN_SECONDS <= value <= MAX_COUNTDOWN_SECONDS:
            return value
    elif key in _TIME_KEYS:
        if isinstance(value, str) and _is_valid_time(value):
            return value
    elif key in _ENABLED_KEYS:
        if isinstance(value, bool):
            return value
    else:
        return value
    logger.warning(f"{LOG_TAG} 配置项 {key} 的值 {value!r} 不合法，已使用默认值 {default!r}")
    return default


def _sanitize(raw: Any) -> Dict[str, Any]:
    """校验配置并补全缺失项；无法识别的键原样保留"""
    defaults = _default_config()
    if not isinstance(raw, dict):
        logger.error(f"{LOG_TAG} 配置文件内容不是 JSON 对象，已使用默认配置")
        return defaults
    config = dict(raw)
    for key, default in defaults.items():
        if key not in raw:
            logger.warning(f"{LOG_TAG} 配置项 {key} 缺失，已使用默认值 {default!r}")
            config[key] = default
        else:
            config[key] = _validate(key, raw[key], default)
    return config


def _write_json(path: Path, data: Dict[str, Any]) -> None:
    """写入 JSON 文件。先写临时文件再替换，避免写入中断导致文件损坏"""
    try:
        fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f"{path.name}.", suffix=".tmp")
    except OSError as e:
        logger.error(f"{LOG_TAG} 无法创建临时文件，保存 {path.name} 失败：{e}")
        return
    temp_path = Path(temp_name)
    try:
        with open(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=4)
            f.write("\n")
        temp_path.replace(path)
    except (OSError, TypeError, ValueError) as e:
        logger.error(f"{LOG_TAG} 保存 {path.name} 失败：{e}")
        with suppress(OSError):
            temp_path.unlink()  # 临时文件清理失败无关紧要


class PluginConfig:
    """插件配置（config.json）的读取、校验与保存。

    配置在插件启动时读取一次；修改配置文件后需重启 Class Widgets 生效。
    """

    def __init__(self, directory: str):
        self.file_path = Path(directory) / CONFIG_FILENAME
        self.values: Dict[str, Any] = {}
        self.load()

    def load(self) -> None:
        """读取并校验配置。文件不存在时生成默认配置；文件损坏时使用默认配置"""
        try:
            with open(self.file_path, encoding="utf-8") as f:
                raw = json.load(f)
        except FileNotFoundError:
            self.values = _default_config()
            self.save()
            return
        except (OSError, ValueError) as e:
            logger.error(f"{LOG_TAG} 读取 {CONFIG_FILENAME} 失败，已使用默认配置：{e}")
            self.values = _default_config()
            return
        self.values = _sanitize(raw)

    def save(self) -> None:
        """把当前配置写入文件"""
        _write_json(self.file_path, self.values)

    def is_enabled(self, spec: TaskSpec) -> bool:
        """任务是否启用"""
        return bool(self.values[spec.enabled_key])

    def task_time(self, spec: TaskSpec) -> time:
        """任务的触发时间"""
        return time.fromisoformat(self.values[spec.time_key])


class RunState:
    """记录各任务最近一次触发的日期，保证同一任务同一天只执行一次（CW 重启后依然有效）"""

    def __init__(self, directory: str):
        self.file_path = Path(directory) / RUN_STATE_FILENAME
        self._dates: Dict[str, str] = {}
        try:
            with open(self.file_path, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            return
        except (OSError, ValueError) as e:
            logger.warning(f"{LOG_TAG} 读取 {RUN_STATE_FILENAME} 失败，将忽略执行记录：{e}")
            return
        if isinstance(data, dict):
            self._dates = data

    def has_run_today(self, key: str, today: str) -> bool:
        """任务今天是否已经触发过（today 为 ISO 格式日期，如 2026-12-05）"""
        return self._dates.get(key) == today

    def mark_run(self, key: str, today: str) -> None:
        """记录任务已于今天触发；只保留今天的记录"""
        self._dates = {k: v for k, v in self._dates.items() if v == today}
        self._dates[key] = today
        _write_json(self.file_path, self._dates)
