# -*- coding: utf-8 -*-
"""Общее для всех тестов: изоляция от настоящих данных и поддельные ссылки.

Импортировать ПЕРВЫМ, раньше любого модуля приложения. Он подменяет папку
данных (ZAPRETPP_DATA) на временную - иначе тесты писали бы в настоящий
%LOCALAPPDATA%\\ZapretPlusPlus\\profiles.json.

Все ссылки здесь поддельные: адреса из TEST-NET (203.0.113.0/24),
UUID из единиц, ключи из счётчика. Настоящих vless:// в тестах не бывает.
"""

import base64
import os
import shutil
import sys
import tempfile
import atexit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# ZPP_APP_DIR - копия app/ для мутационной проверки (mutation.py)
APP = os.environ.get("ZPP_APP_DIR") or os.path.join(ROOT, "app")

TMP = tempfile.mkdtemp(prefix="zpp-test-")
os.environ["ZAPRETPP_DATA"] = TMP
os.environ["XRAY_APP_NO_BROWSER"] = "1"
os.environ.setdefault("PYTHONUTF8", "1")
atexit.register(shutil.rmtree, TMP, True)

if APP not in sys.path:
    sys.path.insert(0, APP)

import storage  # noqa: E402

if os.path.normcase(storage.DATA_DIR) != os.path.normcase(os.path.normpath(TMP)):
    raise SystemExit("ОСТАНОВЛЕНО: storage смотрит в %s, а не во временную папку. "
                     "support.py надо импортировать раньше модулей приложения."
                     % storage.DATA_DIR)

# Настоящий xray.exe - только для `xray -test` над временным конфигом.
# Ничего в его папке не пишется. Нет файла - эти проверки пропускаются.
_local = os.environ.get("LOCALAPPDATA") or ""
REAL_XRAY_DIR = os.environ.get("ZPP_TEST_XRAY_DIR") or os.path.join(_local, "ZapretPlusPlus")
REAL_XRAY = os.path.join(REAL_XRAY_DIR, "xray.exe")


def reset_store():
    """Чистая папка данных перед тестом."""
    sa = sys.modules.get("system_api")
    if sa is not None:
        sa._ours_seen[0] = 0.0            # «ядро только что было нашим» между тестами не течёт
    for name in os.listdir(TMP):
        path = os.path.join(TMP, name)
        if os.path.isdir(path):
            shutil.rmtree(path, True)
        else:
            os.remove(path)


def _b64(text):
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


UUID = "11111111-2222-3333-4444-555555555555"
# Ключ Reality - 32 байта в base64url без выравнивания, как у настоящих
PBK = base64.urlsafe_b64encode(bytes(range(32))).decode("ascii").rstrip("=")

VLESS_REALITY = ("vless://%s@203.0.113.10:443?type=tcp&security=reality&pbk=%s"
                 "&sid=ab12&sni=www.example.com&fp=chrome&flow=xtls-rprx-vision"
                 "#Test%%20Reality" % (UUID, PBK))
VLESS_XHTTP = ("vless://%s@203.0.113.11:443?type=xhttp&security=reality&pbk=%s"
               "&sid=cd34&sni=www.example.com&path=%%2Fxh&host=cdn.example.com"
               "&mode=packet-up&extra=%%7B%%22xPaddingBytes%%22%%3A%%22100-1000%%22%%7D"
               "#XHTTP" % (UUID, PBK))
VLESS_SPLITHTTP = ("vless://%s@203.0.113.13:443?type=splithttp&security=tls"
                   "&sni=sh.example.com&path=%%2Fsh#Split" % UUID)
VLESS_HTTPUPGRADE = ("vless://%s@203.0.113.12:443?type=httpupgrade&security=tls"
                     "&sni=hu.example.com&path=%%2Fup&host=hu.example.com#HU" % UUID)
VLESS_WS = ("vless://%s@203.0.113.14:443?type=ws&security=tls&sni=ws.example.com"
            "&path=%%2Fws%%3Fed%%3D2048&host=ws.example.com#WS" % UUID)
VLESS_GRPC = ("vless://%s@203.0.113.15:443?type=grpc&security=tls&sni=g.example.com"
              "&serviceName=svc&mode=multi#GRPC" % UUID)
TROJAN = ("trojan://tr%40pass@203.0.113.20:443?security=tls&sni=tr.example.com"
          "&type=ws&path=%2Ftr#Trojan")
SS_SIP002 = "ss://%s@203.0.113.30:8388#SS%%20new" % _b64("chacha20-ietf-poly1305:sspass")
SS_OLD = "ss://%s#SS%%20old" % _b64("aes-256-gcm:pw:with:colons@203.0.113.31:8388")
VMESS = "vmess://" + _b64('{"add":"203.0.113.40","port":"443","id":"%s"}' % UUID)
HYSTERIA2 = "hysteria2://pw@203.0.113.41:443?sni=h.example.com#H2"
# схемы, которых приложение не понимает (vmess и hysteria2 с 1.3 понимает)
TUIC = "tuic://%s:pw@203.0.113.42:443?congestion_control=bbr#TUIC" % UUID
WIREGUARD = "wireguard://key@203.0.113.43:51820#WG"

SECRETS = (UUID, PBK, "ab12", "cd34", "tr@pass", "sspass")


def b64(text):
    return base64.b64encode(text.encode("utf-8")).decode("ascii")
