// Английский интерфейс (Группа 5). Весь перевод строк окна - здесь, в одном месте.
//
// Окно написано по-русски; в английском режиме ui.js проходит по тексту страницы и
// подменяет строки по словарю EN (ключ - русская строка целиком, пробелы схлопнуты).
// Динамические строки с числами и именами - через RULES (регулярка -> шаблон).
// Не нашлось перевода - строка остаётся русской, ничего не ломается.
// Новый текст в окне: добавь пару сюда; test_ui_i18n следит, что вся разметка index.html переведена.

const ZPP_EN = {
  "Время отмены истекло": "Undo period expired",
  "Проверьте группу назначения": "Check the destination group",
  "Расположение домена изменилось": "The domain has moved",
  "Группа для добавления": "Destination group",
  "Автоматически по каталогу": "Automatic (catalog)",
  "Название новой группы": "New group name",
  "Вставьте ссылку подписки, ссылки серверов (по одной на строку) или настройки Happ / v2rayN.": "Paste a subscription URL, server links (one per line), or Happ / v2rayN settings.",
  "https://…, vless://…, happ://… или JSON": "https://\u2026, vless://\u2026, happ://\u2026 or JSON",
  "+ Домен": "+ Domain",
  "Проверьте адрес": "Check the address",
  "Адреса сайтов": "Website addresses",
  "Всё равно добавить оставшиеся": "Add remaining sites anyway",
  "Выбрать группу или ввести название новой": "Select a group or enter a new name",
  "Группа · автоматически": "Group \u00b7 automatic",
  "Домены через пробел или с новой строки": "Domains separated by spaces or new lines",
  "Название группы — до 80 символов": "Group name must be at most 80 characters",
  "Название группы — от 1 до 80 символов": "Group name must be 1\u201380 characters",
  "Создать группу": "Create group",
  "Подписка или импорт Happ / v2rayN": "Subscription or Happ / v2rayN import",
  "Ссылка подписки, Happ или конфигурация v2rayN": "Subscription link, Happ or v2rayN configuration",
  "Найти сервис": "Find a service",
  "Какие серверы и группы затронуты": "Affected servers and groups",
  "Закреплённых групп нет": "No pinned groups",
  "Показаны маршруты через недоступные серверы. Сами сайты здесь не проверяются.": "Routes using unavailable servers. Individual sites have not been tested.",
  // ---- шапка, вкладки
  "Zapret++ - панель": "Zapret++ - panel",
  "раздельная маршрутизация": "split routing",
  "Загружаю…": "Loading…",
  "Обновить": "Update",
  "Проверить все": "Check all",
  "Применить": "Apply",
  "Отключить": "Turn off",
  "Включить": "Turn on",
  "Маршруты": "Routes",
  "Обход DPI": "DPI bypass",
  "Система": "System",
  "Telegram": "Telegram",
  // ---- маршруты: подписка и ссылки
  "Добавить серверы": "Add servers",
  "Подписка": "Subscription",
  "Одна ссылка от продавца вместо ручного ввода каждого сервера. Список обновляется сам, а трафик на ходу уходит на живой сервер, если текущий перестал отвечать.":
    "One link from the seller instead of entering every server by hand. The list updates itself, and traffic moves to a live server on the fly if the current one stops responding.",
  "Добавить": "Add",
  "Своя ссылка": "Your own link",
  "Ссылки": "Links",
  "или": "or",
  ", можно несколько - по одной в строке. Порт назначится сам, свободный.":
    ", several allowed - one per line. A free port is assigned automatically.",
  "Домены из текущего конфига": "Domains from the current config",
  "Нашлись в": "Found in",
  ". Выбери влеску, к которой их привязать.": ". Pick the profile to attach them to.",
  "Привязать все": "Attach all",
  "Подписки нет. Без неё приложение работает по одной влеске, но переключаться на живой сервер ему будет не на что.":
    "No subscription. Without it the app works with a single profile and has nothing to switch to if it goes down.",
  "— не привязана —": "— not attached —",
  "Профиль:": "Profile:",
  "Привязать": "Attach",
  "Подписка отвязана": "Subscription detached",
  "Убрать": "Remove",
  "Тяну…": "Fetching…",
  "Меряю…": "Measuring…",
  // ---- маршруты: группы, домены
  "Пока ни одной влески. Вставь ссылку vless:// в поле выше.": "No profiles yet. Paste a vless:// link in the field above.",
  "Нет доменов, порт не занят": "No domains, port not in use",
  "Не проверялась": "Not checked",
  "Живая": "Alive",
  "Не отвечает": "Not responding",
  "Трафик мимо туннеля": "Traffic bypasses the tunnel",
  "Порт закрыт": "Port closed",
  "Заменить ссылку": "Replace link",
  "Новый сервер, все домены останутся": "New server, all domains stay",
  "Удалить": "Delete",
  "Свой порт, всё в туннель:": "Own port, everything via tunnel:",
  "Порт изменён": "Port changed",
  "не занимается, пока нет доменов": "not in use until there are domains",
  "Доменов нет. Добавь домен или готовый сервис - тогда влеска заработает.":
    "No domains. Add a domain or a ready-made service and the profile will start working.",
  "spotify.com, geosite:telegram или ссылка на сайт": "spotify.com, geosite:telegram or a site link",
  "Добавить домен": "Add domain",
  "Проверить сайт: вставь адрес, который не открывается": "Check a site: paste an address that doesn't open",
  "Проверить сайт": "Check site",
  "Проверяю…": "Checking…",
  "Домен добавлен": "Domain added",
  "Готовый сервис:": "Ready-made service:",
  "Добавить группу": "Add group",
  "Добавить все сервисы": "Add all services",
  "Добавляю…": "Adding…",
  "Показать домены": "Show domains",
  "Свернуть": "Collapse",
  "Перенести всю группу к другой влеске": "Move the whole group to another profile",
  "Авто — переключается": "Auto - switches",
  "Выбрать единственный сервер для группы": "Choose the only server this group can use",
  "Удалить группу": "Delete group",
  "Убрать домен": "Remove domain",
  "Все сервисы каталога разом": "All catalog services at once",
  "Это домены, которые из России не открываются: мессенджеры, ИИ-сервисы, соцсети. Лишние потом легко убрать.":
    "These are domains that are blocked in Russia: messengers, AI services, social networks. Extras are easy to remove later.",
  "(сервера нет!)": "(no such server!)",
  // ---- маршруты: вкладка (routes.js)
  "домен": "domain", "домена": "domains", "доменов": "domains",
  "группе": "group", "группах": "groups",
  "Ничего не найдено": "Nothing found",
  "Ни один сервер не отвечает": "No server is responding",
  "Серверы ещё проверяются": "Servers are still being checked",
  "Файл слишком большой для списка групп": "The file is too large for a group list",
  "Это не JSON-файл": "This is not a JSON file",
  "Это не файл групп Zapret++": "This is not a Zapret++ group file",
  "Применяю настройки…": "Applying settings…",
  "Есть неприменённые изменения": "There are unapplied changes",
  "Применить сейчас": "Apply now",
  "Отменить": "Cancel",
  "Не применять само; изменения останутся, применить можно кнопкой": "Don't apply automatically; changes stay, you can apply with the button",
  "Какой сервер сейчас, станет видно после применения": "The current server will be visible after applying",
  "Серверы подписки": "Subscription servers",
  "не отвечает": "not responding",
  "не проверялся": "not checked yet",
  "Найти домен или группу": "Find a domain or group",
  "Развернуть все": "Expand all",
  "Свернуть все": "Collapse all",
  "Группы доменов:": "Domain groups:",
  "Экспорт в файл": "Export to file",
  "Только названия, цвета и домены: без ссылок и ключей": "Names, colors and domains only: no links or keys",
  "Импорт из файла": "Import from file",
  // ---- Обход DPI
  "Discord и YouTube - zapret": "Discord and YouTube - zapret",
  "Отдельный механизм, к туннелю отношения не имеет: лечит блокировки прямо в сетевом стеке. Через него Discord и YouTube ходят напрямую, на полной скорости провайдера.":
    "A separate mechanism, unrelated to the tunnel: it fixes blocking right in the network stack. Discord and YouTube go directly through it, at your provider's full speed.",
  "Читаю состояние…": "Reading state…",
  "Установлен": "Installed", "нет": "no", "Служба": "Service", "работает": "running",
  "Версия": "Version", "неизвестна": "unknown", "Папка приложения": "App folder",
  "Стратегия": "Strategy", "выключен": "off", "включён": "on",
  "Проверить обновление": "Check for update",
  "Поставить из сборки": "Install from bundle",
  "Скачать с GitHub": "Download from GitHub",
  "Подобрать стратегию": "Find a strategy",
  "Подбор не удался": "Strategy search failed",
  "Открыть проверку вручную": "Open the check manually",
  "Открыть меню zapret": "Open the zapret menu",
  "Стратегия:": "Strategy:",
  "Установить службу": "Install service",
  "Удалить службу": "Remove service",
  "Выключен": "Off",
  "TCP и UDP": "TCP and UDP", "Только TCP": "TCP only", "Только UDP": "UDP only",
  "только TCP": "TCP only", "только UDP": "UDP only",
  "Записать режим": "Save mode",
  "после смены нужна переустановка службы": "the service must be reinstalled after changing",
  "Работаю…": "Working…",
  "Состояние не прочиталось": "State could not be read",
  "Состояние установки не прочиталось": "Install state could not be read",
  // ---- Система
  "Вход в Windows и диагностика": "Windows startup and diagnostics",
  "Показывать значок при входе в Windows": "Show the tray icon when Windows starts",
  "Сохранить отчёт": "Save report",
  "Что не так?": "What is wrong?",
  "Значок в трее": "Tray icon",
  "Панель живёт и без открытой вкладки: у часов есть значок с меню (открыть окно, включить или отключить, статус, выйти). Оттуда же приходят уведомления: ядро упало или не поднялось, подписка кончается (за 3 дня), вышла новая версия.":
    "The panel keeps running without an open tab: there is an icon with a menu near the clock (open window, turn on or off, status, quit). Notifications come from there too: the core crashed or did not start, the subscription is ending (3 days ahead), a new version is out.",
  "Проверить уведомление": "Test notification",
  "Закрыть панель": "Close panel",
  "Звонки через туннель": "Calls through the tunnel",
  "Для FaceTime в браузере. Страницу FaceTime туннель открывает и так, но звук и видео браузер шлёт напрямую на серверы Apple, мимо прокси, - а их провайдер режет и замедляет: звонок соединяется, потом картинка рассыпается на пиксели или пропадает звук. Эта функция заворачивает в туннель весь трафик к сетям Apple, включая звук и видео. Остальной трафик она не трогает.":
    "For FaceTime in the browser. The tunnel opens the FaceTime page as is, but the browser sends audio and video straight to Apple servers, bypassing the proxy - and your provider cuts and throttles them: the call connects, then the picture breaks into pixels or the sound drops. This feature wraps all traffic to Apple networks, audio and video included, into the tunnel. Other traffic is untouched.",
  "Нужны права администратора - на включение и выключение: создаётся виртуальный сетевой адаптер. Дальше работает сама, в том числе после перезагрузки.":
    "Administrator rights are needed to turn it on and off: a virtual network adapter is created. After that it works on its own, including after a reboot.",
  "Защитник Windows": "Windows Defender",
  "Microsoft Defender иногда принимает программу за вредоносную: она не подписана, а проверка по поведению ошибается на таких файлах. Тогда он удаляет":
    "Microsoft Defender sometimes takes the program for malware: it is unsigned, and behavior-based scanning is wrong about such files. Then it deletes",
  ". Кнопка добавляет в исключения только этот файл (и будущие":
    ". The button excludes only this file (and future",
  "рядом с ним), а не всю папку. Проверка именно этого файла отключится - нажимайте, только если доверяете источнику.":
    "next to it), not the whole folder. Scanning of this very file is disabled - press only if you trust the source.",
  "Исключить из проверки Defender": "Exclude from Defender scanning",
  "Нужны права администратора. Если Defender уже удалил файл, до запуска поможет":
    "Administrator rights are needed. If Defender has already deleted the file, you can get started with",
  "из релиза: запустить его, потом скачать exe заново.": "from the release: run it, then download the exe again.",
  "Версия приложения": "App version",
  "Новые версии берутся из релизов на GitHub. Когда выходит новая, вверху появляется кнопка «Обновить»: панель скачает её, сверит контрольную сумму и перезапустится сама.":
    "New versions come from GitHub releases. When one is out, an \"Update\" button appears at the top: the panel downloads it, verifies the checksum and restarts itself.",
  "Проверить обновления": "Check for updates",
  "Создать ярлык в меню «Пуск»": "Create a Start menu shortcut",
  "Ярлык ведёт на тот файл, который сейчас запущен. Если программа лежит в «Загрузках» или в другой папке, ярлык нужен, чтобы открывать её из «Пуска».":
    "The shortcut points to the file that is running now. If the program sits in Downloads or another folder, the shortcut lets you open it from the Start menu.",
  "Размер пакета (MTU)": "Packet size (MTU)",
  "Если по дороге до интернета пакеты режутся, а сообщение об этом блокируется, крупные пакеты исчезают молча. Пинг идёт, DNS отвечает, а сайты виснут на середине загрузки — и выглядит это в точности как блокировка.":
    "If packets get cut on the way to the internet and the notice about it is blocked, large packets vanish silently. Ping works, DNS answers, but sites hang halfway through loading - and it looks exactly like blocking.",
  "Измерить": "Measure",
  "Исправить": "Fix",
  "Нужен администратор. Значение сохранится после перезагрузки.": "Administrator required. The value persists after a reboot.",
  "Удалить приложение": "Uninstall the app",
  "Настроить автозапуск": "Set up autostart",
  "Починить прокси": "Fix proxy",
  "Вернуть системный прокси на туннель": "Point the system proxy back to the tunnel",
  "Чиню…": "Fixing…",
  "Качаю…": "Downloading…",
  "Скачиваю…": "Downloading…",
  "Разворачиваю…": "Unpacking…",
  "Перезапускаюсь…": "Restarting…",
  "Включаю…": "Turning on…",
  "Выключаю…": "Turning off…",
  "Отключаю…": "Turning off…",
  "Выключить": "Turn off",
  "Настраиваю, это может занять пару минут…": "Setting up, this can take a couple of minutes…",
  "Жду подтверждения прав администратора…": "Waiting for administrator confirmation…",
  "Жду подтверждения администратора…": "Waiting for administrator confirmation…",
  "Всё настроено и переживёт перезагрузку": "All set and will survive a reboot",
  "Настройка не закончена": "Setup is not finished",
  "Приложение отключено": "The app is turned off",
  "Осталась прежняя установка": "A previous installation remains",
  "Забрать управление": "Take over",
  "Нет интернета": "No internet",
  "Сломалось приложение": "The app is broken",
  // ---- шапка: статусы
  "Ядро": "Core", "не запущено": "not running", "наше держит порт": "ours holds the port",
  "Порт": "Port", "слушает": "listening", "закрыт": "closed",
  "Системный прокси": "System proxy",
  // ---- диалоги (system.js)
  "Удалить приложение?": "Uninstall the app?",
  "Удалить zapret": "Remove zapret",
  "Служба, драйвер и папка zapret. Без галочки Discord и YouTube продолжат работать.":
    "The zapret service, driver and folder. Without the tick Discord and YouTube keep working.",
  "Удалить файлы приложения": "Delete app files",
  "Отмена": "Cancel",
  "Первый запуск": "First run",
  "Пропустить": "Skip",
  "Настроить": "Set up",
  "Настраиваю…": "Setting up…",
  "Закрыть": "Close",
  "Попробовать ещё раз": "Try again",
  "Вставьте ссылку подписки от продавца (https://…) или ссылку сервера (vless://…). Дальше приложение всё настроит само и проверит, что YouTube открывается.":
    "Paste the subscription link from your seller (https://…) or a server link (vless://…). The app will set everything up and check that YouTube opens.",
  // ---- Группа 5: сводка трафика, быстрое добавление, язык
  "Трафик через туннель": "Tunnel traffic",
  "Сколько данных прошло через туннель с запуска ядра. Xray считает по выходам (профилям), а не по группам доменов: у профиля перечислены его группы.":
    "How much data passed through the tunnel since the core started. Xray counts per outbound (profile), not per domain group: each profile lists its groups.",
  "Счётчиков пока нет: ядро не запущено или конфиг ещё не применён.": "No counters yet: the core is not running or the config is not applied yet.",
  "Через туннель": "Through the tunnel",
  "Мимо туннеля": "Bypassing the tunnel",
  "Всего через туннель": "Total through the tunnel",
  "Отправлено": "Sent",
  "Получено": "Received",
  "Быстрое добавление сайта": "Quick add a site",
  "Вставь адрес сайта: приложение проверит его напрямую и через туннель и добавит в нужную группу каталога.":
    "Paste a site address: the app checks it directly and through the tunnel and adds it to the right catalog group.",
  "Адрес сайта, например example.com": "Site address, e.g. example.com",
  "Проверить и добавить": "Check and add",
  "Всё равно добавить": "Add anyway",
  "Уже в группе": "Already in group",
  "Добавлено в группу": "Added to group",
  "Не похоже на адрес сайта: нужен вид example.com": "Doesn't look like a site address: use the form example.com",
  "Сначала добавь подписку или ссылку сервера": "Add a subscription or a server link first",
  "Нет рабочей влески - сравнить не с чем": "No working profile - nothing to compare with",
  "Напрямую закрыт, через туннель открывается - добавляй": "Blocked directly, opens through the tunnel - add it",
  "Напрямую отказ по адресу, через туннель отвечает - добавляй": "Refused directly by address, answers through the tunnel - add it",
  "Открывается и так, и так - туннель не нужен": "Opens both ways - the tunnel is not needed",
  "Напрямую работает; через туннель ответ другой, туннель не нужен": "Works directly; different answer through the tunnel, the tunnel is not needed",
  "Не отвечает ни напрямую, ни через туннель - дело не в блокировке": "No answer either directly or through the tunnel - it's not about blocking",
  "Язык": "Language",
  "vless://uuid@host:443?security=reality&…#Имя": "vless://uuid@host:443?security=reality&…#Name",
  "Б": "B", "КБ": "KB", "МБ": "MB", "ГБ": "GB", "ТБ": "TB",
  "К содержимому": "Skip to content",
  // ---- сообщения сервера
  "Нет связи с панелью: она закрыта или перезапускается": "No connection to the panel: it is closed or restarting",
  "Ошибка запроса": "Request failed",
  "Конфиг записан": "Config written",
  "Профиль не найден": "Profile not found",
  "Нет такой страницы": "No such page",
  "Нет такого метода": "No such method",
  "Пустой адрес": "Empty address",
  "Запрос не из окна приложения отклонён": "Request not from the app window was rejected",
  "Панель перезапущена - обновите вкладку": "The panel was restarted - reload the tab",
  "Дождись окончания текущей операции, потом повтори": "Wait for the current operation to finish, then retry",
  "Подтвердить": "Confirm",
  "Действия профиля": "Profile actions",
  "Действия группы": "Group actions",
  "Удалить профиль": "Delete profile",
  "Снять закрепление": "Unpin group",
  "Отключить приложение": "Turn off app",
  "Закрыть уведомление": "Dismiss notification",
  "Если пропал интернет или что-то сломалось": "If internet is gone or something broke",
  "Если вы не можете решить проблему - Отключите утилиту с помощью кнопки Отключить.":
    "If you cannot solve the problem - turn off the utility using the Disable button.",
  "Нажмите «Применить» вверху или «Что не так?» выше, чтобы увидеть причину.":
    "Click Apply at the top or What's wrong? above to see the cause.",
  "Если панель открыта, нажмите «Отключить» в правом верхнем углу — это выключит прокси, ядро и zapret, ничего не удаляя.":
    "If the panel is open, click Disable in the top right corner — this turns off proxy, core, and zapret without deleting anything.",
  "Если окно не открывается: завершите процессы ZapretPlusPlus / panel.exe (включая фоновый сторож) в Диспетчере задач и выключите прокси 127.0.0.1:10819 в параметрах сети Windows. Удаление задачи из Планировщика не останавливает уже запущенный сторож.":
    "If the window does not open: end ZapretPlusPlus / panel.exe processes (including the background keeper) in Task Manager and disable proxy 127.0.0.1:10819 in Windows network settings. Removing the Task Scheduler entry does not stop an already running keeper.",
};

// Динамические строки: [регулярка по всей строке или её части, шаблон с $1..]
const ZPP_RULES = [
  [/уже покрыт /g, "already covered by "],
  [/ · уже в «/g, " · already in «"],
  [/^Перенести в «/g, "Move to «"],
  [/^Удалён /g, "Removed "],
  [/(\d+)\s*мс/g, "$1 ms"],
  [/(\d+)\s*мин\b/g, "$1 min"],
  [/(\d+)\s*шт\./g, "$1 pcs"],
  [/(\d+)\s*дн\./g, "$1 d"],
  [/(\d)\s*ТБ/g, "$1 TB"],
  [/(\d)\s*ГБ/g, "$1 GB"],
  [/(\d)\s*МБ/g, "$1 MB"],
  [/(\d)\s*КБ/g, "$1 KB"],
  [/(\d)\s*Б(?![А-Яа-яЁё])/g, "$1 B"],
  [/(\d+)\s*серв\./g, "$1 srv"],
  [/применятся через (\d+) с/g, "applies in $1 s"],
  [/Всего (\d+) (?:домен(?:а|ов)?) в (\d+) (?:группе|группах)/g, "Total $1 domains in $2 groups"],
  [/Найдено (\d+) в (\d+) (?:группе|группах)/g, "Found $1 in $2 groups"],
  [/Сейчас идёт через «([^»]*)»/g, "Currently going through «$1»"],
  [/не отвечают: (\d+) из (\d+)/g, "not responding: $1 of $2"],
  [/(\d+) (?:домен(?:а|ов)?)\b/g, "$1 domains"],
  [/Закреплена за «([^»]*)»\./g, "Pinned to «$1»."],
  [/Только «([^»]*)»/g, "Only «$1»"],
  [/Добавлено в «([^»]*)»/g, "Added to «$1»"],
  [/Добавлено доменов: (\d+), групп стало (\d+)/g, "Domains added: $1, groups now $2"],
  [/Удалить группу «([^»]*)» целиком\? Доменов в ней: (\d+)/g, "Delete group «$1» completely? Domains in it: $2"],
  [/Удалить «?([^»?]*)»? вместе с её доменами\?/g, "Delete $1 together with its domains?"],
  [/Уже в группе «([^»]*)»/g, "Already in group «$1»"],
  [/Добавлено в группу «([^»]*)»/g, "Added to group «$1»"],
  [/порт (\d+) занят чужим процессом \(([^)]*)\)/g, "port $1 is held by a foreign process ($2)"],
  [/Порт (\d+)/g, "Port $1"],
];

function zppNorm(text) {
  return String(text).replace(/\s+/g, " ").trim();
}

// Перевод одной строки. Нет перевода - возвращает её же.
function zppTranslate(text, lang) {
  if (lang !== "en" || !text) return text;
  const lead = text.match(/^\s*/)[0];
  const tail = text.match(/\s*$/)[0];
  const key = zppNorm(text);
  if (!key || !/[А-Яа-яЁё]/.test(key)) return text;
  if (Object.prototype.hasOwnProperty.call(ZPP_EN, key)) return lead + ZPP_EN[key] + tail;
  // «Ядро:» - метка с двоеточием переводится как метка без него
  const colon = key.match(/^(.*[^:\s]):$/);
  if (colon && Object.prototype.hasOwnProperty.call(ZPP_EN, colon[1])) return lead + ZPP_EN[colon[1]] + ":" + tail;
  let out = key;
  for (const rule of ZPP_RULES) out = out.replace(rule[0], rule[1]);
  return out === key ? text : lead + out + tail;
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { ZPP_EN, ZPP_RULES, zppTranslate, zppNorm };
}
