"""comtypes.client - High level client level COM support package."""

import ctypes
import logging

from comtypes import RevokeActiveObject, automation
from comtypes.client import dynamic, lazybind
from comtypes.client._activeobj import RegisterActiveObject
from comtypes.client._code_cache import _find_gen_dir
from comtypes.client._constants import Constants
from comtypes.client._events import GetEvents, PumpEvents, ShowEvents
from comtypes.client._generate import GetModule
from comtypes.client._managing import GetBestInterface, _manage, wrap_outparam
from comtypes.hresult import *  # noqa

gen_dir = _find_gen_dir()
import comtypes.gen

### for testing
##gen_dir = None

logger = logging.getLogger(__name__)


# backwards compatibility:
wrap = GetBestInterface

# Should we do this for POINTER(IUnknown) also?
ctypes.POINTER(automation.IDispatch).__ctypes_from_outparam__ = wrap_outparam  # type: ignore

from comtypes.client._activeobj import GetActiveObject
from comtypes.client._create import (
    CoGetObject,
    CreateObject,
    GetClassObject,
)

# fmt: off
__all__ = [
    "CoGetObject",
    "CreateObject",
    "GetActiveObject",
    "GetClassObject",
    "GetEvents",
    "GetModule",
    "PumpEvents",
    "ShowEvents",
]
# fmt: on
