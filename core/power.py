"""Windows 睡眠与关机。命令行与原程序完全一致。"""
import subprocess
import threading

from loguru import logger

from . import LOG_TAG

SLEEP_COMMAND = ("rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0")
SHUTDOWN_COMMAND = ("shutdown", "/s", "/t", "0")


def execute_sleep() -> None:
    """执行 Windows 睡眠"""
    _run_system_command(SLEEP_COMMAND, "睡眠")


def execute_shutdown() -> None:
    """执行 Windows 关机"""
    _run_system_command(SHUTDOWN_COMMAND, "关机")


def _run_system_command(command: tuple, action: str) -> None:
    """在后台线程执行系统命令。

    睡眠命令要到电脑被唤醒后才会返回，不能放在 CW 主线程里等待；
    命令和 check=True 的行为与原程序 subprocess.run(..., check=True) 一致。
    """
    def worker() -> None:
        try:
            subprocess.run(command, check=True)
            logger.info(f"{LOG_TAG} 已执行{action}命令：{' '.join(command)}")
        except Exception as e:
            logger.error(f"{LOG_TAG} 执行{action}失败：{e}")

    threading.Thread(target=worker, name=f"class-moments-{action}", daemon=True).start()
