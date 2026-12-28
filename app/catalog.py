# -*- coding: utf-8 -*-
"""Встроенный каталог сервисов: имя, цвет, домены.

Нужен в двух местах: разложить уже привязанные домены по группам
и дать быстро добавить сервис целиком, не вспоминая его домены.

Списки собраны по результатам сетевых проверок и документации сервисов.
Кроме основных адресов, здесь есть домены входа, загрузки содержимого
и обновлений.
"""

# Цвета берём отсюда, чтобы группы не сливались. Порядок важен:
# чем выше сервис, тем раньше он заберёт себе подходящий домен.
SERVICES = [
    {
        "key": "telegram", "name": "Telegram", "color": "sky",
        # geosite покрывает основное, но t.me и telegram.org проверены
        # отдельно: напрямую не открываются вовсе
        "domains": ["geosite:telegram", "geoip:telegram",
                    "t.me", "telegram.org", "telegram.me",
                    # telesco.pe отдаёт превью и медиа из каналов
                    "telegram.dog", "telesco.pe"],
    },
    {
        "key": "whatsapp", "name": "WhatsApp", "color": "green",
        # Блокировка двойная: провайдер и подменяет DNS (все домены
        # сваливаются на один мёртвый адрес), и режет сами адреса.
        # Поэтому мало разблокировать веб, нужны серверные домены на
        # whatsapp.net: g. держит переписку, mmg. и pps. - медиа и аватарки.
        "domains": ["geosite:whatsapp", "whatsapp.com", "whatsapp.net", "wa.me"],
    },
    # Веб-версия FaceTime режется по имени сайта (SNI): к тому же адресу
    # с именем www.icloud.com соединение проходит, с facetime.apple.com -
    # тишина. Остальное Apple открыто. Но это только страница: звук и
    # видео идут по UDP прямо на ретрансляторы Apple, мимо прокси, - для
    # них в «Системе» есть «Звонки через туннель».
    {
        "key": "facetime", "name": "FaceTime", "color": "green",
        "domains": ["facetime.apple.com"],
    },
    # Discord и YouTube обычно тянет zapret, он умеет ещё и голос по UDP,
    # чего прокси не может. Но у мобильных операторов DPI жёстче, и там
    # ни одна стратегия может не подойти. Тогда туннель - запасной путь:
    # переписка и видео заработают, голос всё равно останется на zapret.
    {
        "key": "discord", "name": "Discord", "color": "indigo",
        "domains": ["geosite:discord", "discord.com", "discord.gg",
                    "discord.media",
                    # старое имя, клиент до сих пор им пользуется:
                    # media.discordapp.net отдаёт вложения и картинки
                    "discordapp.com", "discordapp.net", "discordcdn.com"],
    },
    {
        "key": "youtube", "name": "YouTube", "color": "rose",
        # googlevideo.com - это сами видеопотоки. Через туннель они пойдут,
        # но съедят весь трафик подписки, поэтому включать стоит только
        # если zapret на этой сети не справляется.
        "domains": ["geosite:youtube", "youtube.com", "youtu.be",
                    "ytimg.com", "ggpht.com", "googlevideo.com",
                    "youtubei.googleapis.com"],
    },
    {
        "key": "spotify", "name": "Spotify", "color": "green",
        "domains": ["geosite:spotify", "spotify.com", "scdn.co", "spotifycdn.com"],
    },
    {
        "key": "openai", "name": "ChatGPT", "color": "teal",
        # chat.openai.com и auth.openai.com напрямую отдают 403,
        # через туннель 200 - вход без них не работает
        "domains": ["openai.com", "chatgpt.com", "oaistatic.com",
                    "oaiusercontent.com", "sora.com", "oaistatsig.com",
                    "ct.sendgrid.net", "intercom.io", "intercomcdn.com",
                    "cdn.openaimerge.com", "cdn.workos.com", "challenges.cloudflare.com",
                    "forwarder.workos.com", "frontend-apps-multi-region.workos.com",
                    "humb.apple.com", "images.workoscdn.com", "js.stripe.com",
                    "o207216.ingest.sentry.io", "o33249.ingest.sentry.io",
                    "rum.browser-intake-datadoghq.com", "setup.workos.com", "workos.imgix.net"],
    },
    {
        "key": "anthropic", "name": "Claude", "color": "orange",
        # claudeusercontent.com - песочница артефактов, напрямую 451.
        # Без него страница открывается, а её содержимое нет.
        "domains": ["claude.ai", "claude.com", "anthropic.com",
                    "claudeusercontent.com", "claude.app", "claudemcpcontent.com",
                    "http-intake.logs.us5.datadoghq.com", "browser-intake-us5-datadoghq.com",
                    "support.claude.com", "tokenwave.ru"],
    },
    {
        "key": "notion", "name": "Notion", "color": "slate",
        # notion.com напрямую не отвечает вовсе, хотя notion.so отвечает
        "domains": ["notion.so", "notion.com", "notion.site", "notion-static.com"],
    },
    {
        "key": "microsoft", "name": "Microsoft Store", "color": "blue",
        "domains": [
            "store.microsoft.com", "apps.microsoft.com",
            "storeedgefd.dsx.mp.microsoft.com", "displaycatalog.mp.microsoft.com",
            "licensing.mp.microsoft.com", "purchase.mp.microsoft.com",
            "login.live.com",
        ],
    },
    {
        "key": "nvidia", "name": "NVIDIA", "color": "green",
        # geosite:nvidia покрывает базовый набор, а явные корневые домены
        # дополняют его для каталога, драйверов, NVIDIA App, GeForce NOW,
        # Developer/CUDA/NGC, региональных сайтов и приобретённых сервисов.
        "domains": [
            "geosite:nvidia",
            # Основные и региональные домены NVIDIA (Xray матчит все поддомены:
            # download.*, international.download.*, developer.*, ngc.*, gfe.*, etc.)
            "nvidia.com", "nvidia.net", "nvidia.org", "nvidia.ai", "nvidia.io",
            "nvidia.dev", "nvidia.cloud", "nvidia.tv", "nvidia.asia", "nvidia.eu",
            "nvidia.cn", "nvidia.ru", "nvidia.de", "nvidia.fr", "nvidia.it",
            "nvidia.es", "nvidia.nl", "nvidia.pl", "nvidia.se", "nvidia.no",
            "nvidia.fi", "nvidia.dk", "nvidia.cz", "nvidia.at", "nvidia.be",
            "nvidia.ch", "nvidia.ro", "nvidia.lu", "nvidia.jp", "nvidia.in",
            "nvidia.tw", "nvidia.mx", "nvidia.ae", "nvidia.hk", "nvidia.sg",
            "nvidia.la", "nvidia.ca",
            "nvidia.co.uk", "nvidia.co.kr", "nvidia.co.jp", "nvidia.co.in",
            "nvidia.co.at", "nvidia.co.nz", "nvidia.co.za", "nvidia.co.il",
            "nvidia.com.au", "nvidia.com.br", "nvidia.com.tr", "nvidia.com.ua",
            "nvidia.com.tw", "nvidia.com.mx", "nvidia.com.pe", "nvidia.com.pl",
            "nvidia.com.ve",
            "nvda.com", "nvda.ws", "nvidia-ai.com", "nvidiaforhp.com",
            # GeForce, GeForce NOW, Shield, Tegra, GameWorks, PhysX, GTC
            "geforce.com", "geforce.cn", "geforce.eu", "geforce.ru",
            "geforce.de", "geforce.fr", "geforce.co.uk", "geforce.co.kr",
            "geforce.com.tw", "geforcenow.com", "nvidiagrid.net",
            "shotwithgeforce.com", "nvidiagameworks.com", "nvidiashield.com",
            "physx.com",
            "tegrazone.com", "tegrazone.co", "tegrazone.jp", "tegrazone.kr",
            "tegrazone.co.kr",
            "gputechconf.com", "gputechconf.eu", "gputechconf.cn",
            "gputechconf.in", "gputechconf.jp", "gputechconf.co.kr",
            "gputechconf.com.au", "gputechconf.com.tw",
            # Поддержка и вспомогательные домены NVIDIA на сторонних зонах
            "nvidia.custhelp.com", "nvidia.tt.omtrdc.net", "nvidia.demdex.net",
            # Дочерние и приобретённые сервисы NVIDIA (сети, ЦОД, AI, оркестрация)
            "mellanox.com", "cumulusnetworks.com", "brightcomputing.com",
            "excelero.com", "swiftstack.com", "run.ai", "brev.dev", "deci.ai",
            "octo.ai", "octoai.ai", "lepton.ai", "deepmap.ai", "parabricks.com",
            "shoreline.io", "omni-ml.com",
        ],
    },
    {
        "key": "github", "name": "GitHub", "color": "violet",
        "domains": ["github.com", "githubusercontent.com", "githubassets.com",
                    "github.io", "github.dev", "ghcr.io"],
    },
    {
        "key": "twitter", "name": "X / Twitter", "color": "slate",
        # twimg.com - картинки и видео, без него лента пустая
        "domains": ["geosite:twitter", "x.com", "twitter.com", "twimg.com",
                    "t.co", "x.ai"],
    },
    {
        "key": "instagram", "name": "Instagram", "color": "pink",
        "domains": ["geosite:instagram", "instagram.com", "cdninstagram.com",
                    "fbcdn.net"],
    },
    {
        "key": "facebook", "name": "Facebook", "color": "blue",
        "domains": ["geosite:facebook", "facebook.com", "fb.com", "fbcdn.net",
                    "meta.com"],
    },
    {
        "key": "reddit", "name": "Reddit", "color": "orange",
        "domains": ["reddit.com", "redd.it", "redditstatic.com", "redditmedia.com"],
    },
    {
        "key": "steam", "name": "Steam", "color": "slate",
        # Облачные сохранения Steam лежат сразу в трёх облаках. Azure и Google
        # доступны, а Amazon режется наглухо, и игра, чьё сохранение попало
        # туда, не синхронизируется: в cloud_log.txt это видно как
        # result Timeout. Корзину под файл Valve выбирает сама, поэтому нужен
        # шаблон, а не перечисление: steamcloud-sto, -dub, -frf, -us-east3...
        "domains": ["geosite:steam", "steampowered.com", "steamcommunity.com",
                    "steamstatic.com",
                    r"regexp:(?i)^steamcloud.*\.amazonaws\.com$"],
    },
    {
        "key": "figma", "name": "Figma", "color": "pink",
        "domains": ["figma.com", "figma.site", "figma-alpha-api.s3-us-west-2.amazonaws.com"],
    },
    {
        "key": "medium", "name": "Medium", "color": "green",
        "domains": ["medium.com", "miro.medium.com"],
    },
    {
        "key": "soundcloud", "name": "SoundCloud", "color": "orange",
        # sndcdn.com - сами звуковые файлы
        "domains": ["soundcloud.com", "sndcdn.com"],
    },
    {
        "key": "patreon", "name": "Patreon", "color": "rose",
        "domains": ["patreon.com", "patreonusercontent.com"],
    },
    {
        "key": "grok", "name": "Grok", "color": "slate",
        "domains": ["grok.com", "x.ai"],
    },
    {
        "key": "openrouter", "name": "OpenRouter", "color": "violet",
        "domains": ["openrouter.ai"],
    },
    {
        "key": "antigravity", "name": "Google Antigravity", "color": "blue",
        "domains": [
            "antigravity.google", "antigravity.google.com",
            "antigravity.googleapis.com", "antigravity-pa.googleapis.com",
            "antigravity-unleash.goog", "aicode.googleapis.com",
            "cloudcode-pa.googleapis.com", "daily-cloudcode-pa.googleapis.com",
            "daily-cloudcode-pa.sandbox.googleapis.com",
            "autopush-cloudcode-pa.sandbox.googleapis.com",
            # Вход в Google, обмен токенов и ресурсы экрана входа.
            "accounts.google.com", "oauth2.googleapis.com", "www.googleapis.com",
            "ssl.gstatic.com", "www.gstatic.com", "lh3.googleusercontent.com",
            "sts.googleapis.com", "iamcredentials.googleapis.com",
            # Gemini Enterprise: глобальные, региональные и mTLS-адреса.
            "businessaicode.googleapis.com", "businessaicode.mtls.googleapis.com",
            "businessaicode.us.rep.googleapis.com", "businessaicode.eu.rep.googleapis.com",
            "aiplatform.googleapis.com", "aiplatform.mtls.googleapis.com",
            "aiplatform.us.rep.googleapis.com", "aiplatform.eu.rep.googleapis.com",
            "discoveryengine.googleapis.com", "discoveryengine.mtls.googleapis.com",
            "us-discoveryengine.googleapis.com", "us-discoveryengine.mtls.googleapis.com",
            "eu-discoveryengine.googleapis.com", "eu-discoveryengine.mtls.googleapis.com",
            # Установщики, автообновления, расширения и служебные запросы.
            "antigravity-cli-auto-updater-974169037036.us-central1.run.app",
            "antigravity-hub-auto-updater-974169037036.us-central1.run.app",
            "edgedl.me.gvt1.com", "dl.google.com", "storage.googleapis.com",
            "open-vsx.org", "chromewebstore.google.com", "play.google.com",
            "feedback-pa.googleapis.com", "firebaselogging-pa.googleapis.com",
            "play.googleapis.com",
        ],
    },
    {
        "key": "gemini", "name": "Google AI", "color": "teal",
        # Сетевой блокировки у Gemini нет: все его домены отвечают одинаково
        # и напрямую, и через туннель. Ограничение у Google своё - он смотрит
        # на адрес уже вошедшего пользователя. Поэтому в туннель нужны и сам
        # чат, и его backend: geminiweb-pa отдаёт ответы модели.
        "domains": ["gemini.google.com", "gemini.app.google",
                    "gemini.gstatic.com", "geminiweb-pa.clients6.google.com",
                    "aistudio.google.com", "notebooklm.google.com",
                    "ai.google.dev", "generativelanguage.googleapis.com"],
    },
    {
        "key": "huggingface", "name": "Hugging Face", "color": "amber",
        "domains": ["huggingface.co", "hf.co"],
    },
    {
        "key": "bbc", "name": "BBC", "color": "rose",
        "domains": ["bbc.com", "bbc.co.uk", "bbci.co.uk"],
    },
    {
        "key": "linkedin", "name": "LinkedIn", "color": "blue",
        "domains": ["linkedin.com", "licdn.com"],
    },
    {
        "key": "news", "name": "Новости", "color": "rose",
        "domains": ["dw.com", "meduza.io", "svoboda.org", "themoscowtimes.com",
                    "currenttime.tv", "rferl.org"],
    },
    {
        "key": "mail", "name": "Почта Proton и Tuta", "color": "violet",
        "domains": ["proton.me", "protonmail.com", "protonvpn.com",
                    "tutanota.com", "tuta.com"],
    },
    {
        "key": "dropbox", "name": "Dropbox", "color": "blue",
        "domains": ["dropbox.com", "dropboxusercontent.com", "dropboxstatic.com"],
    },
    {
        "key": "imgur", "name": "Imgur", "color": "green",
        "domains": ["imgur.com", "imgur.io"],
    },
    {
        "key": "dailymotion", "name": "Dailymotion", "color": "sky",
        "domains": ["dailymotion.com", "dmcdn.net"],
    },
    {
        "key": "speedtest", "name": "Speedtest", "color": "amber",
        "domains": ["speedtest.net", "ookla.com"],
    },
    {
        "key": "rutracker", "name": "Rutracker", "color": "slate",
        "domains": ["rutracker.org", "rutrk.org", "rutracker.cc"],
    },
    {
        "key": "flibusta", "name": "Флибуста", "color": "orange",
        "domains": ["flibusta.is", "flibusta.site"],
    },
    {
        "key": "google", "name": "Google", "color": "teal",
        # Полный набор Google (YouTube и Google AI выше в каталоге сохраняют приоритет при подборе).
        "domains": [
            "gemini.google.com", "gemini.app.google", "gemini.gstatic.com",
            "geminiweb-pa.clients6.google.com", "aistudio.google.com", "notebooklm.google.com",
            "ai.google.dev", "generativelanguage.googleapis.com", "geosite:google", "google.ai",
            "gmail.com", "googlemail.com", "mail.google.com", "gmail.googleapis.com",
            "imap.gmail.com", "pop.gmail.com", "smtp.gmail.com", "smtp-relay.gmail.com",
            "drive.google.com", "docs.google.com", "sheets.google.com", "slides.google.com",
            "forms.google.com", "forms.gle", "sites.google.com", "workspace.google.com",
            "calendar.google.com", "meet.google.com", "chat.google.com", "keep.google.com",
            "tasks.google.com", "contacts.google.com", "groups.google.com",
            "classroom.google.com", "edu.google", "admin.google.com", "apps.google.com",
            "voice.google.com", "script.google.com", "datastudio.google.com",
            "lookerstudio.google.com", "drive.usercontent.google.com", "clients6.google.com",
            "apis.google.com", "google.com", "www.google.com", "google.ru", "google.com.mx",
            "search.google", "maps.google.com", "maps.app.goo.gl", "mapsplatform.google.com",
            "earth.google.com", "translate.google.com", "translate.googleusercontent.com",
            "images.google.com", "photos.google.com", "photos.app.goo.gl", "news.google.com",
            "books.google.com", "patents.google.com", "scholar.google.com", "trends.google.com",
            "shopping.google.com", "flights.google.com", "travel.google.com",
            "finance.google.com", "artsandculture.google.com", "myaccount.google.com",
            "passwords.google.com", "support.google.com", "policies.google.com",
            "myactivity.google.com", "takeout.google.com", "about.google", "blog.google",
            "withgoogle.com", "thinkwithgoogle.com", "pay.google.com", "wallet.google.com",
            "payments.google.com", "one.google.com", "store.google.com", "tv.google.com",
            "home.google.com", "nest.com", "fitbit.com", "waze.com", "android.com",
            "wearos.google.com", "familylink.google.com", "messages.google.com",
            "fi.google.com", "chrome.com", "chrome.google.com", "developer.chrome.com",
            "chromium.org", "chromiumdash.appspot.com", "dl-ssl.google.com",
            "update.googleapis.com", "safebrowsing.googleapis.com",
            "connectivitycheck.gstatic.com", "connectivitycheck.android.com", "gvt1.com",
            "gvt2.com", "gvt3.com", "googlezip.net", "android.apis.google.com",
            "mtalk.google.com", "fcm.googleapis.com", "youtube.com", "youtu.be",
            "youtube-nocookie.com", "youtubekids.com", "youtubeeducation.com",
            "youtubei.googleapis.com", "googlevideo.com", "ytimg.com", "ggpht.com",
            "cloud.google.com", "console.cloud.google.com", "docs.cloud.google.com",
            "developers.google.com", "google.dev", "googleapis.com", "googleusercontent.com",
            "googlehosted.com", "gstatic.com", "fonts.googleapis.com", "fonts.gstatic.com",
            "cloudfunctions.net", "run.app", "appspot.com", "gcr.io", "pkg.dev", "gke.goog",
            "tunnel.cloudproxy.app", "cloud.goog", "firebase.google.com", "firebaseapp.com",
            "firebaseio.com", "firebasedatabase.app", "firebasestorage.app", "web.app",
            "hosted.app", "pki.goog", "ai.google.com", "deepmind.google", "research.google",
            "labs.google", "labs.google.com", "jules.google", "stitch.withgoogle.com",
            "kaggle.com", "kaggleusercontent.com", "tensorflow.org",
            "colab.research.google.com", "colab.google", "search.google.com", "go.dev",
            "golang.org", "flutter.dev", "dart.dev", "pub.dev", "blogger.com", "blogspot.com",
            "googleblog.com", "dns.google", "recaptcha.net", "googlesource.com",
            "golang.google.cn", "registry.google", "goo.gl", "goo.gle", "g.co",
            "doubleclick.net", "google-analytics.com", "googletagmanager.com",
            "googleadservices.com", "googlesyndication.com", "googletagservices.com",
            "ads.google.com", "adsense.google.com", "admob.google.com",
            "googleads.googleapis.com",
        ],
    },
    {
        "key": "autodesk", "name": "Autodesk", "color": "amber",
        "domains": [
            "accounts.autodesk.com", "idp.auth.autodesk.com", "signin.autodesk.com",
            "profile.autodesk.com", "manage.autodesk.com", "up1.autodesk.com",
            "dds.autodesk.com", "efulfillment.autodesk.com", "emsfs.autodesk.com",
            "assets.delivery.autodesk.com", "autoupdatesvc.delivery.autodesk.com",
            "clientstatesvc.delivery.autodesk.com", "compsvc.delivery.autodesk.com",
            "manifest.delivery.autodesk.com", "update.delivery.autodesk.com",
            "updstsr.delivery.autodesk.com", "up.autodesk.com", "access.clic.autodesk.com",
            "clm.clic.autodesk.com", "cdn.accounts.autodesk.com", "auth.autodesk.com",
            "authn.autodesk.com", "native.auth.autodesk.com", "api.userprofile.autodesk.com",
            "developer.api.autodesk.com", "registeronce.autodesk.com", "vlh.autodesk.com",
            "ipm-aem.autodesk.com", "www.autodesk.com", "cdn.web-platform.io",
            "launchdarkly.com", "hcaptcha.com", "autologon.microsoftazuread-sso.com",
            "autodesk-prod.okta.com",
        ],
    },
    {
        "key": "red_dead_redemption_2", "name": "Red Dead Redemption 2", "color": "rose",
        # Стоит перед Rockstar Games, чтобы rdr2-поддомены попадали сюда раньше rockstargames.com.
        "domains": [
            "reddeadonline.com", "redm.net", "redm.gg", "wheelerrawson.co", "wheelerrawson.com",
            "wheelerrawsonandco.co", "wheelerrawsonandco.com",
            "auth-rdr2-prod.ros.rockstargames.com",
            "challenges-rdr2-prod.ros.rockstargames.com",
            "conductor-rdr2-prod.ros.rockstargames.com",
            "crews-rdr2-prod.ros.rockstargames.com", "feed-rdr2-prod.ros.rockstargames.com",
            "inbox-rdr2-prod.ros.rockstargames.com", "posse-rdr2-prod.ros.rockstargames.com",
            "prs-rdr2-prod.ros.rockstargames.com", "ps-rdr2-prod.ros.rockstargames.com",
            "spap-rdr2-prod.ros.rockstargames.com", "tm-rdr2-prod.ros.rockstargames.com",
            "ugc-rdr2-prod.ros.rockstargames.com",
            "amspdc4-web2-rdr2-prod.ros.rockstargames.com",
            "amssession1-rdr2-prod.ros.rockstargames.com",
            "amssession2-rdr2-prod.ros.rockstargames.com",
            "amssession3-rdr2-prod.ros.rockstargames.com",
            "amssession4-rdr2-prod.ros.rockstargames.com",
            "sjcsession1-rdr2-prod.ros.rockstargames.com",
            "sjcsession2-rdr2-prod.ros.rockstargames.com",
            r"regexp:(?i)^([a-z0-9-]+\.)*([a-z0-9]+-)*(rdr2|rdo|reddead(online|redemption2)?)(-[a-z0-9]+)*(\.[a-z0-9-]+)*\.rockstargames\.com$",
        ],
    },
    {
        "key": "rockstar", "name": "Rockstar Games", "color": "amber",
        "domains": [
            "rockstarnorth.com", "rockstargames.com", "www.rockstargames.com", "rsg.ms",
            "rsg.sc", "support.rockstargames.com", "supportfiles.rockstargames.com",
            "store.rockstargames.com", "signin.rockstargames.com", "activate.rockstargames.com",
            "socialclub.rockstargames.com", "cdn.sc.rockstargames.com",
            "scapi.rockstargames.com", "scui.rockstargames.com", "rgl.rockstargames.com",
            "gamedownloads.rockstargames.com", "downloads.rockstargames.com",
            "patches.rockstargames.com", "media.rockstargames.com",
            "gamedownloads-rockstargames-com.akamaized.net",
            "media-rockstargames-com.akamaized.net", "videos-rockstargames-com.akamaized.net",
            "prod.cloud.rockstargames.com", "prod.hosted.cloud.rockstargames.com",
            "prod-catalog-cloud.rockstargames.com", "prod.ros.rockstargames.com",
            "prod-core.ros.rockstargames.com", "auth-prod.ros.rockstargames.com",
            "rgl-prod.ros.rockstargames.com", "app-rgl-prod.ros.rockstargames.com",
            "auth-rgl-prod.ros.rockstargames.com", "cs-rgl-prod.ros.rockstargames.com",
            "feed-rgl-prod.ros.rockstargames.com", "prs-rgl-prod.ros.rockstargames.com",
            "ps-rgl-prod.ros.rockstargames.com", "rockstar.com", "rockstarwarehouse.com",
            "rockstarindia.com", "rockstarlondon.com", "rockstarnewengland.com",
            "rockstarsandiego.com", "rockstartoronto.com", "lifeinvader.com",
            "prixluxuryrealestate.com", "thediamondcasinoandresort.com",
            "thegrandtheftauto.com", "themusiclocker.com", "circolocorecords.com", "gtav.com",
            "gtavi.com", "overlay.rockstargames.com", "graph.rockstargames.com",
            "videos.rockstargames.com", "prod-locator-cloud.rockstargames.com",
            "prod.telemetry.ros.rockstargames.com", "conductor-prod.ros.rockstargames.com",
            "rockstargames.com.edgekey.net", "gamedownloads-rockstargames.edgekey.net",
            "cfx.re", "fivem.net", "fivem-staging.net", "fivereborn.com", "cfx-services.net",
            "cfx.re.edgekey.net", "cfx-services.net.edgekey.net",
        ],
    },
    {
        "key": "ea_play", "name": "EA Play", "color": "rose",
        "domains": [
            "ea.com", "origin.com", "eaassets-a.akamaihd.net", "origin-a.akamaihd.net",
            "eaplay.com", "easports.com", "electronicarts.com",
        ],
    },
    {
        "key": "roblox", "name": "Roblox", "color": "rose",
        "domains": [
            "rbxcdn.com", "roblox.com", "rbx.com", "rbxinfra.net", "rbxtrk.com",
            "robloxlabs.com", "rbxcdn.net", "arkoselabs.com", "funcaptcha.com",
            "simulprod.com", "robloxdev.com", "rbx.gg",
        ],
    },
    {
        "key": "mega", "name": "MEGA", "color": "rose",
        "domains": [
            "mega.nz", "mega.io", "mega.co.nz",
        ],
    },
    {
        "key": "steam_cloud", "name": "Steam Cloud", "color": "sky",
        "domains": [
            "steamcloud-frf.s3.dualstack.eu-central-1.amazonaws.com",
            "steamcloud-sto.s3.dualstack.eu-north-1.amazonaws.com",
            "steamcloud-dub.s3.dualstack.eu-west-1.amazonaws.com",
        ],
    },
    {
        "key": "steam_decor", "name": "Steam Украшательства", "color": "orange",
        "domains": [
            "klingai.com", "www.vidu.com", "hailuoai.video",
        ],
    },
    {
        "key": "netflix_paramount", "name": "Netflix и Paramount+", "color": "rose",
        "domains": [
            "netflix.com", "paramountplus.com",
        ],
    },
    {
        "key": "whatsmyname_spokeo", "name": "WhatsMyName и Spokeo", "color": "slate",
        "domains": [
            "whatsmyname.app", "spokeo.com",
        ],
    },
    {
        "key": "chess", "name": "Chess.com", "color": "green",
        "domains": [
            "chess.com",
        ],
    },
    {
        "key": "deviantart", "name": "DeviantArt", "color": "pink",
        "domains": [
            "www.deviantart.com",
        ],
    },
    {
        "key": "digital_spy", "name": "Digital Spy", "color": "violet",
        "domains": [
            "forums.digitalspy.com",
        ],
    },
    {
        "key": "itch", "name": "itch.io", "color": "rose",
        "domains": [
            "itch.io",
        ],
    },
    {
        "key": "onedrive_sharepoint", "name": "Microsoft OneDrive / SharePoint", "color": "blue",
        "domains": [
            "svc.ms",
        ],
    },
    {
        "key": "models_dev", "name": "Models.dev", "color": "teal",
        "domains": [
            "models.dev",
        ],
    },
    {
        "key": "musixmatch", "name": "Musixmatch", "color": "orange",
        "domains": [
            "developer.musixmatch.com",
        ],
    },
    {
        "key": "outlast_trials", "name": "Outlast Trials", "color": "sky",
        "domains": [
            r"regexp:(?i)^ec2\.[a-z0-9-]+\.amazonaws\.com$",
        ],
    },
    {
        "key": "rajce", "name": "Rajče", "color": "green",
        "domains": [
            "respect2077.rajce.idnes.cz",
        ],
    },
    {
        "key": "rutor", "name": "Rutor", "color": "slate",
        "domains": [
            "rutor.info",
        ],
    },
    {
        "key": "venmo", "name": "Venmo", "color": "blue",
        "domains": [
            "account.venmo.com",
        ],
    },
    {
        "key": "wikidot", "name": "Wikidot", "color": "slate",
        "domains": [
            "wikidot.com",
        ],
    },
    {
        "key": "wiztree", "name": "WizTree", "color": "blue",
        "domains": [
            "diskanalyzer.com",
        ],
    },
    {
        "key": "other", "name": "Прочее", "color": "amber",
        "domains": [
            "outlook.cloud.microsoft", "apigw.ioh.co.id", "mapgenie.io", "fluxer.gg",
        ],
    },
]

COLORS = ["sky", "green", "teal", "orange", "violet", "pink", "blue", "slate", "amber", "rose"]

OTHER_NAME = "Прочее"
OTHER_COLOR = "amber"


def by_key(key):
    for s in SERVICES:
        if s["key"] == key:
            return s
    return None


def match(domain):
    """К какому сервису относится домен. Возвращает сервис или None."""
    d = domain.lower().strip()
    for s in SERVICES:
        for known in s["domains"]:
            if d == known:
                return s
            # поддомен считаем своим: open.spotify.com -> spotify.com
            if not known.startswith("geo") and d.endswith("." + known):
                return s
    return None


def next_color(used):
    """Цвет, которого ещё нет среди групп профиля."""
    for c in COLORS:
        if c not in used:
            return c
    return COLORS[len(used) % len(COLORS)]
