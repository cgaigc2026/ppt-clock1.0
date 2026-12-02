"""提示音播放。

优先用 Qt 的 QMediaPlayer（wav/mp3 都能放）；
如果这个 Python 装的是精简版 Qt 没有 Multimedia，退回 winsound（只支持 wav）。
两条都不通就静默失败——提示音不该把程序搞崩。
"""

from __future__ import annotations

import os

_player = None
_output = None
_warned = False


def _qt_play(path: str) -> bool:
    global _player, _output, _warned
    try:
        from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
        from PySide6.QtCore import QUrl
    except Exception:
        if not _warned:
            _warned = True
        return False

    try:
        if _player is None:
            from PySide6.QtWidgets import QApplication
            if QApplication.instance() is None:
                return False
            _output = QAudioOutput()
            _player = QMediaPlayer()
            _player.setAudioOutput(_output)
        _player.stop()
        _player.setSource(QUrl.fromLocalFile(path))
        _output.setVolume(1.0)
        _player.play()
        return True
    except Exception:
        return False


def _winsound_play(path: str) -> bool:
    if os.name != "nt":
        return False
    try:
        import winsound
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC)
        return True
    except Exception:
        return False


def play(path: str) -> bool:
    """播放一个音频文件，成功返回 True。"""
    if not path:
        return False
    path = os.path.expanduser(path)
    if not os.path.isfile(path):
        return False
    if _winsound_play(path):
        return True
    return _qt_play(path)


def beep() -> None:
    """没有音频文件时的兜底提示音。"""
    if os.name == "nt":
        try:
            import winsound
            winsound.MessageBeep(winsound.MB_ICONASTERISK)
        except Exception:
            pass
