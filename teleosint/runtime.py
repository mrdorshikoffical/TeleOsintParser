"""Пути программы: обычный запуск из папки и запуск из собранного .exe.

При сборке PyInstaller кладёт шаблоны и статику во временную папку
(sys._MEIPASS), а рядом с .exe остаётся только сам файл. Поэтому
ресурсы читаем из RES_DIR, а кэш и всё, что нужно сохранить между
запусками, — из APP_DIR (папка, где лежит .exe).
"""
import os
import sys

FROZEN = bool(getattr(sys, "frozen", False))

if FROZEN:
    RES_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(sys.executable)))
    APP_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    RES_DIR = os.path.dirname(os.path.abspath(__file__))
    APP_DIR = RES_DIR
