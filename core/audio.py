"""Windows 系统音量控制（pycaw）。实现沿用原程序的 set_volume。"""
from loguru import logger

from ..ClassWidgets.base import load_libs
from . import LOG_TAG

load_libs()  # CW 文档要求：导入插件的第三方库前，先加载插件的 libs/ 目录
from comtypes import CLSCTX_ALL
from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume


def set_volume(volume_percent: int) -> bool:
    """设置系统主音量（0-100%）。成功返回 True；失败时记录日志并返回 False"""
    try:
        devices = AudioUtilities.GetSpeakers()
        interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        volume = interface.QueryInterface(IAudioEndpointVolume)
        volume.SetMasterVolumeLevelScalar(volume_percent / 100.0, None)
        return True
    except Exception as e:
        # 原程序此处直接忽略异常；插件中改为记录日志，便于排查静音/恢复音量不生效的问题
        logger.error(f"{LOG_TAG} 设置系统音量为 {volume_percent}% 失败：{e}")
        return False
