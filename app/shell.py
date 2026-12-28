# -*- coding: utf-8 -*-
"""Как читать вывод PowerShell и консольных программ Windows.

PowerShell 5.1 отдаёт текст в кодировке консоли - на русской Windows
это cp866, - а панель читала его как UTF-8. Латиница проходила, кириллица
превращалась в мусор, и ломалось всё, где в ответе есть русские слова:

  * имя адаптера. Wi-Fi на русской Windows называется «Беспроводная
    сеть» - панель передавала netsh мусор вместо имени, и MTU на ноутбуке
    «отказывался меняться». На ПК с адаптером Ethernet всё работало;
  * отказ в правах администратора. Windows пишет «Операция была отменена
    пользователем», панель искала «отмен» в мусоре и не находила - отказ
    считался успехом.

PS_UTF8 в начале команды велит PowerShell отдавать UTF-8. Без BOM: с ним
в начале ответа появлялся бы невидимый символ.

Вывод обычных консольных программ (schtasks, netsh) PowerShell сначала
читает сам, по кодировке консоли. Если выставить ему UTF-8, он прочитает
их неправильно - поэтому такие программы запускаем напрямую и разбираем
их ответ через decode_oem.
"""

import ctypes

PS_UTF8 = "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false; "


def oem_codepage():
    """Кодировка консоли этой системы: cp866 на русской, cp437 на английской."""
    try:
        return "cp%d" % ctypes.windll.kernel32.GetOEMCP()
    except Exception:
        return "cp866"


def decode_oem(data):
    if not data:
        return ""
    try:
        return data.decode(oem_codepage(), errors="replace")
    except LookupError:
        return data.decode("cp866", errors="replace")
