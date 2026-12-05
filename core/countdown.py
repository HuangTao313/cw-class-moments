"""倒计时动作弹窗（午休睡眠、自动关机共用），迁移自原程序的 ActionCountdown。

原程序是独立进程，用 dialog.exec() 加嵌套事件循环阻塞等待用户操作；插件运行在 CW 的主线程里，
因此改为由信号和 QTimer 驱动的状态机：弹窗显示期间不阻塞事件循环，CW 的其他逻辑照常运行。

交互与原程序一致：
- 倒计时结束：执行 execute_action；
- 点击“延迟 3 分钟”：关闭弹窗，等待 3 分钟后重新开始完整倒计时（之前会再次执行 pre_action）；
- 点击“取消执行”：直接结束，不执行动作；
- 按 Esc 或关闭窗口：弹窗重新弹出，从剩余秒数继续倒计时。
"""
from contextlib import suppress
from enum import Enum
from functools import wraps
from typing import Any, Callable, Optional

from loguru import logger
from PyQt5.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import QWidget
from qfluentwidgets import Dialog

from . import LOG_TAG

COUNTDOWN_INTERVAL_MS = 1000
DELAY_MS = 180000  # “延迟 3 分钟”的等待时长，沿用原程序

DEFAULT_YES_BUTTON_TEXT = "延迟 3 分钟"
DEFAULT_CANCEL_BUTTON_TEXT = "取消执行"


class _State(Enum):
    IDLE = 0
    COUNTDOWN = 1
    DELAYING = 2
    FINISHED = 3


def _abort_on_error(method: Callable) -> Callable:
    """Qt 槽包装：槽内未捕获的异常会触发 CW 的全局异常报告，这里改为记录日志并中止本次动作"""

    @wraps(method)
    def wrapper(self: "CountdownAction", *args: Any, **kwargs: Any) -> Any:
        try:
            return method(self, *args, **kwargs)
        except Exception:
            logger.exception(f"{LOG_TAG} 倒计时动作运行出错，已中止本次动作")
            self.abort()

    return wrapper


class CountdownAction(QObject):
    """通用倒计时动作：显示倒计时弹窗，倒计时结束后执行动作"""

    finished = pyqtSignal()  # 本次动作已结束（已执行动作或已取消）

    def __init__(
        self,
        title: str,
        content_template: str,
        countdown_seconds: int,
        pre_action: Optional[Callable[[], None]] = None,
        execute_action: Optional[Callable[[], None]] = None,
        yes_button_text: str = DEFAULT_YES_BUTTON_TEXT,
        cancel_button_text: str = DEFAULT_CANCEL_BUTTON_TEXT,
    ):
        """
        title: 弹窗标题
        content_template: 内容模板，用 {seconds} 占位倒计时秒数
        countdown_seconds: 倒计时秒数
        pre_action: 弹窗前预先执行的操作（如午休模式立即静音）
        execute_action: 倒计时结束后执行的操作
        """
        super().__init__()
        self._title = title
        self._content_template = content_template
        self._countdown_seconds = countdown_seconds
        self._pre_action = pre_action
        self._execute_action = execute_action
        self._yes_button_text = yes_button_text
        self._cancel_button_text = cancel_button_text

        self._state = _State.IDLE
        self._remaining = 0
        self._dialog: Optional[Dialog] = None
        # 隐藏的父窗口，仅用于托管弹窗（沿用原程序做法）
        self._dialog_parent = QWidget()

        self._countdown_timer = QTimer(self)
        self._countdown_timer.setInterval(COUNTDOWN_INTERVAL_MS)
        self._countdown_timer.timeout.connect(self._on_countdown_tick)
        self._delay_timer = QTimer(self)
        self._delay_timer.setSingleShot(True)
        self._delay_timer.setInterval(DELAY_MS)
        self._delay_timer.timeout.connect(self._on_delay_ended)

    def start(self) -> None:
        """开始倒计时（对应原程序的 run()）"""
        if self._state != _State.IDLE:
            return
        self._run_hook(self._pre_action, "执行前置操作")
        self._remaining = self._countdown_seconds
        self._begin_countdown()

    def is_finished(self) -> bool:
        return self._state == _State.FINISHED

    def is_delaying(self) -> bool:
        return self._state == _State.DELAYING

    def abort(self) -> None:
        """立即结束本次动作：关闭弹窗、停止计时，不执行动作（插件停止时调用）"""
        if self._state == _State.FINISHED:
            return
        self._state = _State.FINISHED
        self._countdown_timer.stop()
        self._delay_timer.stop()
        self._close_dialog()
        self.finished.emit()

    def _begin_countdown(self) -> None:
        """创建并显示弹窗，开始计时"""
        self._state = _State.COUNTDOWN
        self._dialog = self._create_dialog(self._content())
        self._dialog.show()
        self._countdown_timer.start()

    def _content(self) -> str:
        return self._content_template.format(seconds=self._remaining)

    def _create_dialog(self, content: str) -> Dialog:
        dialog = Dialog(self._title, content, self._dialog_parent)
        dialog.setWindowFlags(dialog.windowFlags() | Qt.WindowStaysOnTopHint)  # 窗口置顶

        dialog.yesButton.setText(self._yes_button_text)
        dialog.cancelButton.setText(self._cancel_button_text)

        # 解除内置的“点击即关闭”行为，按钮点击完全由下面的槽处理
        for button in (dialog.yesButton, dialog.cancelButton):
            with suppress(TypeError, RuntimeError):  # 内置连接不存在时无需解除
                button.clicked.disconnect()
        dialog.yesButton.clicked.connect(self._delay)
        dialog.cancelButton.clicked.connect(self._cancel)
        dialog.rejected.connect(self._on_dialog_rejected)  # Esc 或关闭窗口
        return dialog

    def _close_dialog(self, accept: Optional[bool] = None) -> None:
        """关闭并销毁当前弹窗；accept 为 True/False 时分别以 accept()/reject() 关闭"""
        dialog, self._dialog = self._dialog, None
        if dialog is None:
            return
        if accept is True:
            dialog.accept()
        elif accept is False:
            dialog.reject()
        else:
            dialog.hide()
        dialog.deleteLater()

    @staticmethod
    def _run_hook(hook: Optional[Callable[[], None]], what: str) -> None:
        """执行外部传入的操作；异常不能抛回 Qt 事件循环，这里统一记录日志"""
        if hook is None:
            return
        try:
            hook()
        except Exception:
            logger.exception(f"{LOG_TAG} {what}时出错")

    @_abort_on_error
    def _on_countdown_tick(self) -> None:
        """每秒更新倒计时显示"""
        if self._state != _State.COUNTDOWN:
            return
        self._remaining -= 1
        if self._remaining > 0:
            self._dialog.contentLabel.setText(self._content())
            return
        # 倒计时结束：关闭弹窗并执行动作
        self._countdown_timer.stop()
        self._state = _State.FINISHED
        self._close_dialog(accept=True)
        self._run_hook(self._execute_action, "执行动作")
        self.finished.emit()

    @_abort_on_error
    def _delay(self, *_: Any) -> None:
        """点击“延迟 3 分钟”（clicked 信号会附带 checked 参数，此处忽略）"""
        if self._state != _State.COUNTDOWN:
            return
        self._countdown_timer.stop()
        self._state = _State.DELAYING
        self._close_dialog(accept=True)
        self._delay_timer.start()

    @_abort_on_error
    def _on_delay_ended(self) -> None:
        """延迟结束：重置倒计时秒数后重新开始（对应原程序的 _wait_and_restart）"""
        if self._state != _State.DELAYING:
            return
        self._run_hook(self._pre_action, "执行前置操作")
        self._remaining = self._countdown_seconds
        self._begin_countdown()

    @_abort_on_error
    def _cancel(self, *_: Any) -> None:
        """点击“取消执行”（clicked 信号会附带 checked 参数，此处忽略）"""
        if self._state != _State.COUNTDOWN:
            return
        self._countdown_timer.stop()
        self._state = _State.FINISHED  # 先置为结束，_close_dialog 触发的 rejected 才不会被当成 Esc
        self._close_dialog(accept=False)
        self.finished.emit()

    @_abort_on_error
    def _on_dialog_rejected(self) -> None:
        """弹窗被 Esc 或关闭窗口关闭：重新弹出，从剩余秒数继续倒计时"""
        if self._state != _State.COUNTDOWN:
            return
        self._countdown_timer.stop()
        self._close_dialog()
        self._begin_countdown()
