"""UI strings: Uzbek (default), English, Russian. tr("key", **fmt); unknown keys fall back to English, then key."""
from __future__ import annotations

import locale

STRINGS: dict[str, dict[str, str]] = {
    "app.name": {"uz": "Dictator", "en": "Dictator", "ru": "Dictator"},
    "tray.open": {"uz": "Dictator'ni ochish", "en": "Open Dictator", "ru": "Открыть Dictator"},
    "tray.chat": {"uz": "Chat", "en": "Chat", "ru": "Чат"},
    "tray.start": {"uz": "Agentni ishga tushirish", "en": "Start the agent", "ru": "Запустить агента"},
    "tray.stop": {"uz": "Agentni to'xtatish", "en": "Stop the agent", "ru": "Остановить агента"},
    "tray.quit": {"uz": "Chiqish", "en": "Quit", "ru": "Выход"},
    "page.home": {"uz": "Bosh sahifa", "en": "Home", "ru": "Главная"},
    "page.chat": {"uz": "Chat", "en": "Chat", "ru": "Чат"},
    "page.model": {"uz": "Model", "en": "Model", "ru": "Модель"},
    "page.agent": {"uz": "Agent kompyuteri", "en": "Agent computer", "ru": "Компьютер агента"},
    "page.telegram": {"uz": "Telegram", "en": "Telegram", "ru": "Telegram"},
    "page.bot": {"uz": "Telegram bot", "en": "Telegram bot", "ru": "Telegram-бот"},
    "page.dictation": {"uz": "Diktovka", "en": "Dictation", "ru": "Диктовка"},
    "page.windows": {"uz": "Windows boshqaruvi", "en": "Windows control", "ru": "Управление Windows"},
    "page.memory": {"uz": "Xotira", "en": "Memory", "ru": "Память"},
    "page.secrets": {"uz": "Maxfiy kalitlar", "en": "Secrets", "ru": "Секреты"},
    "page.activity": {"uz": "Faoliyat jurnali", "en": "Activity", "ru": "Журнал"},
    "page.about": {"uz": "Dastur haqida", "en": "About", "ru": "О программе"},
    "phase.stopped": {"uz": "To'xtatilgan", "en": "Stopped", "ru": "Остановлен"},
    "phase.provisioning": {"uz": "Tayyorlanmoqda", "en": "Preparing", "ru": "Подготовка"},
    "phase.starting": {"uz": "Ishga tushmoqda", "en": "Starting", "ru": "Запуск"},
    "phase.ready": {"uz": "Tayyor", "en": "Ready", "ru": "Готов"},
    "phase.stopping": {"uz": "To'xtatilmoqda", "en": "Stopping", "ru": "Остановка"},
    "phase.failed": {"uz": "Xatolik", "en": "Failed", "ru": "Ошибка"},
    "btn.start": {"uz": "Ishga tushirish", "en": "Start", "ru": "Запустить"},
    "btn.stop": {"uz": "To'xtatish", "en": "Stop", "ru": "Остановить"},
    "btn.restart": {"uz": "Qayta ishga tushirish", "en": "Restart", "ru": "Перезапустить"},
    "btn.send": {"uz": "Yuborish", "en": "Send", "ru": "Отправить"},
    "btn.attach": {"uz": "Fayl", "en": "File", "ru": "Файл"},
    "btn.new_chat": {"uz": "Yangi suhbat", "en": "New chat", "ru": "Новый чат"},
    "btn.save": {"uz": "Saqlash", "en": "Save", "ru": "Сохранить"},
    "btn.add": {"uz": "Qo'shish", "en": "Add", "ru": "Добавить"},
    "btn.remove": {"uz": "O'chirish", "en": "Remove", "ru": "Удалить"},
    "btn.allow": {"uz": "Ruxsat berish", "en": "Allow", "ru": "Разрешить"},
    "btn.deny": {"uz": "Rad etish", "en": "Don't Allow", "ru": "Запретить"},
    "btn.reset_agent": {"uz": "Agentni tozalash", "en": "Reset the agent", "ru": "Сбросить агента"},
    "chk.always": {"uz": "Doim shunday javob berish", "en": "Always", "ru": "Всегда"},
    "home.title": {"uz": "Agentingizni sozlang", "en": "Set up your agent", "ru": "Настройте агента"},
    "home.step.model": {"uz": "Modelni tanlang va kalit kiriting", "en": "Choose a model and add a key",
                        "ru": "Выберите модель и добавьте ключ"},
    "home.step.agent": {"uz": "Agent kompyuterini tayyorlang", "en": "Prepare the agent's computer",
                        "ru": "Подготовьте компьютер агента"},
    "home.step.telegram": {"uz": "Telegram akkauntini ulang", "en": "Connect your Telegram account",
                           "ru": "Подключите аккаунт Telegram"},
    "home.step.bot": {"uz": "Telegram botni ulang (ixtiyoriy)", "en": "Connect a Telegram bot (optional)",
                      "ru": "Подключите Telegram-бота (необязательно)"},
    "chat.placeholder": {"uz": "Xabar yozing…", "en": "Write a message…", "ru": "Написать сообщение…"},
    "chat.not_ready": {"uz": "Agent hali tayyor emas.", "en": "The agent isn't ready yet.",
                       "ru": "Агент ещё не готов."},
    "chatgpt.title": {"uz": "ChatGPT obunasi (Codex orqali kirish)", "en": "ChatGPT plan (Codex sign-in)",
                      "ru": "Подписка ChatGPT (вход через Codex)"},
    "chatgpt.sign_in": {"uz": "ChatGPT bilan kirish", "en": "Sign in with ChatGPT", "ru": "Войти через ChatGPT"},
    "chatgpt.starting": {"uz": "Kirish kodi olinmoqda…", "en": "Getting a sign-in code…",
                         "ru": "Получаю код входа…"},
    "chatgpt.code": {"uz": "Brauzerda {url} ochildi. Shu kodni kiriting (nusxalandi): {code}<br>"
                           "Keyin ChatGPT akkauntingiz bilan ruxsat bering. Dictator o'zi kutib turadi.",
                     "en": "{url} opened in your browser. Enter this code (copied): {code}<br>"
                           "Then approve with your ChatGPT account. Dictator waits for it.",
                     "ru": "В браузере открыт {url}. Введите этот код (скопирован): {code}<br>"
                           "Затем подтвердите вход своим аккаунтом ChatGPT. Dictator ждёт."},
    "chatgpt.browser": {"uz": "Brauzerda ChatGPT'ga kiring…", "en": "Sign in to ChatGPT in the browser…",
                        "ru": "Войдите в ChatGPT в браузере…"},
    "chatgpt.connecting": {"uz": "Kirildi. Obunadagi modellar olinmoqda…",
                           "en": "Signed in. Getting the plan's models…",
                           "ru": "Вход выполнен. Получаю модели подписки…"},
    "chatgpt.done": {"uz": "ChatGPT ulandi, model: {model}. Agent qayta ishga tushirilmoqda.",
                     "en": "ChatGPT connected, model: {model}. Restarting the agent.",
                     "ru": "ChatGPT подключён, модель: {model}. Перезапускаю агента."},
    "chatgpt.failed": {"uz": "ChatGPT'ga kirib bo'lmadi: {error}", "en": "ChatGPT sign-in failed: {error}",
                       "ru": "Не удалось войти в ChatGPT: {error}"},
    "model.provider": {"uz": "Provayder", "en": "Provider", "ru": "Провайдер"},
    "model.model": {"uz": "Model", "en": "Model", "ru": "Модель"},
    "model.key": {"uz": "API kalit", "en": "API key", "ru": "API-ключ"},
    "model.key_saved": {"uz": "Kalit saqlangan (shifrlangan)", "en": "Key saved (encrypted)",
                        "ru": "Ключ сохранён (зашифрован)"},
    "model.base_url": {"uz": "Manzil (OpenAI-mos)", "en": "Base URL (OpenAI-compatible)",
                       "ru": "Адрес (совместимый с OpenAI)"},
    "agent.mode": {"uz": "Ishlash rejimi", "en": "Run mode", "ru": "Режим работы"},
    "agent.mode.native": {"uz": "To'liq boshqaruv (Windows'da)", "en": "Full control (on Windows)",
                          "ru": "Полный контроль (в Windows)"},
    "agent.mode.docker": {"uz": "Izolyatsiya (Docker)", "en": "Isolated (Docker)", "ru": "Изоляция (Docker)"},
    "agent.mode.native_warning": {
        "uz": "Bu rejimda agent kompyuteringizda siz kabi ishlaydi: dastur o'rnatadi, fayllarni o'zgartiradi, "
              "PowerShell buyruqlarini bajaradi. Begona xabarlarni o'qigan sessiyadagi xavfli amallar baribir "
              "sizdan so'raladi.",
        "en": "In this mode the agent acts on your PC as you: it can install programs, change files and run "
              "PowerShell. Risky actions after it read other people's messages still ask you first.",
        "ru": "В этом режиме агент работает на вашем ПК от вашего имени: устанавливает программы, меняет файлы, "
              "выполняет PowerShell. Рискованные действия после чтения чужих сообщений всё равно требуют "
              "подтверждения."},
    "agent.internet": {"uz": "Agentga internet", "en": "Internet for the agent", "ru": "Интернет для агента"},
    "agent.auto_approve": {"uz": "Buyruqlarni so'ramasdan bajarish", "en": "Run commands without asking",
                           "ru": "Выполнять команды без подтверждения"},
    "agent.cpus": {"uz": "Protsessorlar", "en": "CPUs", "ru": "Процессоры"},
    "agent.memory": {"uz": "Xotira (MB)", "en": "Memory (MB)", "ru": "Память (МБ)"},
    "agent.restart_needed": {"uz": "O'zgarish agent qayta ishga tushganda kuchga kiradi.",
                             "en": "Takes effect when the agent restarts.",
                             "ru": "Вступит в силу после перезапуска агента."},
    "secrets.hint": {"uz": "Agent kalitlarni nomi bilan so'raydi; qiymatlar faqat shu yerda kiritiladi va chatga "
                           "hech qachon chiqmaydi.",
                     "en": "The agent asks for keys by name; values are typed only here and never go through "
                           "the chat.",
                     "ru": "Агент запрашивает ключи по имени; значения вводятся только здесь и никогда не "
                           "попадают в чат."},
    "secrets.name": {"uz": "Nomi (masalan GITHUB_TOKEN)", "en": "Name (e.g. GITHUB_TOKEN)",
                     "ru": "Имя (например GITHUB_TOKEN)"},
    "secrets.value": {"uz": "Qiymati", "en": "Value", "ru": "Значение"},
    "area.unavailable": {"uz": "Bu bo'lim hali o'rnatilmagan.", "en": "This part isn't installed yet.",
                         "ru": "Этот раздел ещё не установлен."},
    "approve.title": {"uz": "Dictator ruxsat so'rayapti", "en": "Dictator asks for permission",
                      "ru": "Dictator запрашивает разрешение"},
    "loosen.confirm": {"uz": "Bu xavfsizlikni kamaytiradi. Davom etasizmi?",
                       "en": "This loosens security. Continue?", "ru": "Это снижает защиту. Продолжить?"},
    "about.text": {
        "uz": "Dictator for Windows — Telegram'ning macOS uchun Dictator dasturining Windows versiyasi. Agent "
              "(Hermes) kompyuteringizda yoki izolyatsiyalangan Docker konteynerida ishlaydi; model kaliti faqat "
              "Dictator proksisida qo'shiladi.",
        "en": "Dictator for Windows — a Windows port of Telegram's Dictator for macOS. The agent (Hermes) runs on "
              "your PC or in an isolated Docker container; the model key is added only by Dictator's proxy.",
        "ru": "Dictator for Windows — порт Dictator для macOS от Telegram. Агент (Hermes) работает на вашем ПК или "
              "в изолированном контейнере Docker; ключ модели добавляет только прокси Dictator."},
}

# Area settings pages (app/pages)
STRINGS.update({
    "ui.saved": {"uz": "Saqlandi.", "en": "Saved.", "ru": "Сохранено."},
    "ui.refresh": {"uz": "Yangilash", "en": "Refresh", "ru": "Обновить"},
    "ui.loop_not_running": {"uz": "Dictator hali ishga tushmagan, birozdan so'ng qayta urinib ko'ring.",
                            "en": "Dictator hasn't finished starting; try again in a moment.",
                            "ru": "Dictator ещё запускается; попробуйте чуть позже."},
    "rule.allow": {"uz": "Ruxsat", "en": "Allow", "ru": "Разрешить"},
    "rule.confirm": {"uz": "So'rash", "en": "Ask", "ru": "Спрашивать"},
    "rule.deny": {"uz": "Hech qachon", "en": "Never", "ru": "Никогда"},
    # Telegram
    "tg.tab.account": {"uz": "Akkaunt", "en": "Account", "ru": "Аккаунт"},
    "tg.tab.permissions": {"uz": "Ruxsatlar", "en": "Permissions", "ru": "Разрешения"},
    "tg.tab.activity": {"uz": "Agent nima qildi", "en": "Agent activity", "ru": "Действия агента"},
    "tg.state.no_api": {"uz": "Avval api_id va api_hash kiriting", "en": "Enter api_id and api_hash first",
                        "ru": "Сначала введите api_id и api_hash"},
    "tg.state.signed_out": {"uz": "Telegram akkaunti ulanmagan", "en": "No Telegram account signed in",
                            "ru": "Аккаунт Telegram не подключён"},
    "tg.state.code_sent": {"uz": "Kod yuborildi", "en": "Code sent", "ru": "Код отправлен"},
    "tg.state.password_needed": {"uz": "Ikki bosqichli parol kerak", "en": "Two-step password needed",
                                 "ru": "Нужен пароль двухэтапной проверки"},
    "tg.state.qr_waiting": {"uz": "QR kod skanerlanishi kutilmoqda", "en": "Waiting for the QR code scan",
                            "ru": "Ожидание сканирования QR-кода"},
    "tg.state.ready": {"uz": "Telegram ulangan", "en": "Telegram connected", "ru": "Telegram подключён"},
    "tg.api.title": {"uz": "Telegram API kaliti", "en": "Telegram API key", "ru": "Ключ Telegram API"},
    "tg.api.hint": {
        "uz": "Dictator Telegram'ga sizning nomingizdan ulanishi uchun <b>api_id</b> va <b>api_hash</b> kerak. "
              "Ularni <a href='https://my.telegram.org'>my.telegram.org</a> saytida olasiz: telefon raqamingiz "
              "bilan kiring → «API development tools» → ilova yarating (nomi va tavsifi ixtiyoriy) → chiqqan "
              "api_id va api_hash ni shu yerga yozing. Ular faqat shu kompyuterda shifrlangan holda saqlanadi.",
        "en": "Dictator needs an <b>api_id</b> and <b>api_hash</b> to connect to Telegram as you. Get them at "
              "<a href='https://my.telegram.org'>my.telegram.org</a>: sign in with your phone number → "
              "\"API development tools\" → create an app (any name) → copy api_id and api_hash here. They are "
              "stored encrypted on this PC only.",
        "ru": "Чтобы Dictator подключился к Telegram от вашего имени, нужны <b>api_id</b> и <b>api_hash</b>. "
              "Получите их на <a href='https://my.telegram.org'>my.telegram.org</a>: войдите по номеру телефона → "
              "«API development tools» → создайте приложение (любое название) → скопируйте api_id и api_hash "
              "сюда. Они хранятся в зашифрованном виде только на этом ПК."},
    "tg.api.saved": {"uz": "saqlangan (shifrlangan)", "en": "saved (encrypted)", "ru": "сохранён (зашифрован)"},
    "tg.login.title": {"uz": "Telegram'ga kirish", "en": "Sign in to Telegram", "ru": "Вход в Telegram"},
    "tg.login.hint": {
        "uz": "Kirish kodi Telegram ilovangizga keladi. Kodni va (bo'lsa) ikki bosqichli parolni faqat shu "
              "oynaga o'zingiz yozasiz — ular agentga, chatga yoki jurnalga hech qachon tushmaydi.",
        "en": "The login code arrives in your Telegram app. You type the code and (if set) your two-step password "
              "only in this window — they never reach the agent, the chat or the log.",
        "ru": "Код входа придёт в ваше приложение Telegram. Код и (если есть) пароль двухэтапной проверки вы "
              "вводите только в этом окне — они никогда не попадают к агенту, в чат или в журнал."},
    "tg.login.phone": {"uz": "Telefon:", "en": "Phone:", "ru": "Телефон:"},
    "tg.login.send_code": {"uz": "Kod yuborish", "en": "Send code", "ru": "Отправить код"},
    "tg.login.qr": {"uz": "QR kod bilan kirish", "en": "Sign in with a QR code", "ru": "Войти по QR-коду"},
    "tg.login.code": {"uz": "Kod:", "en": "Code:", "ru": "Код:"},
    "tg.login.confirm": {"uz": "Tasdiqlash", "en": "Confirm", "ru": "Подтвердить"},
    "tg.login.password": {"uz": "Parol:", "en": "Password:", "ru": "Пароль:"},
    "tg.login.sign_in": {"uz": "Kirish", "en": "Sign in", "ru": "Войти"},
    "tg.login.qr_hint": {
        "uz": "Telefoningizda Telegram → Sozlamalar → Qurilmalar → «Qurilmani ulash» ni bosing va shu kodni "
              "skanerlang.",
        "en": "On your phone open Telegram → Settings → Devices → \"Link Desktop Device\" and scan this code.",
        "ru": "На телефоне откройте Telegram → Настройки → Устройства → «Подключить устройство» и отсканируйте "
              "этот код."},
    "tg.login.qr_no_image": {
        "uz": "QR rasm uchun «qrcode» paketi o'rnatilmagan. Bu havolani QR kodga aylantirib skanerlang:",
        "en": "The \"qrcode\" package isn't installed, so here is the link to turn into a QR code and scan:",
        "ru": "Пакет «qrcode» не установлен; превратите эту ссылку в QR-код и отсканируйте:"},
    "tg.login.qr_refresh": {"uz": "Yangi QR kod", "en": "New QR code", "ru": "Новый QR-код"},
    "tg.login.cancel": {"uz": "Bekor qilish", "en": "Cancel", "ru": "Отмена"},
    "tg.ready.title": {"uz": "Ulangan akkaunt", "en": "Signed-in account", "ru": "Подключённый аккаунт"},
    "tg.ready.as": {"uz": "Kirilgan: <b>{name}</b>", "en": "Signed in as <b>{name}</b>",
                    "ru": "Вход выполнен: <b>{name}</b>"},
    "tg.ready.logout": {"uz": "Chiqish", "en": "Sign out", "ru": "Выйти"},
    "tg.ready.logout_confirm": {
        "uz": "Bu sessiya Telegram'da yakunlanadi va agent akkauntingizdan foydalana olmaydi. Chiqasizmi?",
        "en": "This ends the session at Telegram and the agent can no longer use your account. Sign out?",
        "ru": "Сессия в Telegram будет завершена, и агент больше не сможет пользоваться аккаунтом. Выйти?"},
    "tg.perm.enabled": {"uz": "Agent Telegram'da amal bajara oladi", "en": "The agent may act in Telegram",
                        "ru": "Агент может действовать в Telegram"},
    "tg.perm.full": {"uz": "To'liq ruxsat (Full Access)", "en": "Full Access", "ru": "Полный доступ"},
    "tg.perm.full_hint": {
        "uz": "To'liq ruxsatda «So'rash» qoidali amallar sizdan so'ramasdan bajariladi. Eng xavfli amallar, "
              "avtomatik (hook, jadval) yozuvlar va ko'p narsaga tegadigan amallar baribir so'raladi.",
        "en": "With Full Access, actions set to Ask run without asking. The riskiest actions, writes made by hooks "
              "or schedules, and actions that touch many items still ask.",
        "ru": "При полном доступе действия с правилом «Спрашивать» выполняются без вопроса. Самые рискованные "
              "действия, записи из хуков и расписаний и массовые действия всё равно спрашивают."},
    "tg.perm.max_messages": {"uz": "Bir martada o'qiladigan xabarlar:", "en": "Messages read at once:",
                             "ru": "Сообщений за один раз:"},
    "tg.perm.actions": {"uz": "Amallar bo'yicha qoidalar", "en": "Rules per action", "ru": "Правила по действиям"},
    "tg.perm.search": {"uz": "Amalni qidirish…", "en": "Search actions…", "ru": "Поиск действия…"},
    "tg.perm.action": {"uz": "Amal", "en": "Action", "ru": "Действие"},
    "tg.perm.rule": {"uz": "Qoida", "en": "Rule", "ru": "Правило"},
    "tg.perm.other": {"uz": "Boshqa", "en": "Other", "ru": "Другое"},
    "tg.perm.set_selected": {"uz": "Tanlanganlarga:", "en": "Set selected to:", "ru": "Для выбранных:"},
    "tg.perm.select_first": {"uz": "Avval ro'yxatdan amal yoki guruhni tanlang.",
                             "en": "Select an action or a group first.",
                             "ru": "Сначала выберите действие или группу."},
    "tg.perm.blocked": {"uz": "Agentdan yopilgan chatlar", "en": "Chats blocked for the agent",
                        "ru": "Чаты, закрытые для агента"},
    "tg.perm.blocked_hint": {"uz": "Agent bu chatlarni o'qiy olmaydi va ularga yoza olmaydi.",
                             "en": "The agent can't read or write these chats.",
                             "ru": "Агент не может читать эти чаты и писать в них."},
    "tg.perm.block": {"uz": "Chatni yopish", "en": "Block a chat", "ru": "Закрыть чат"},
    "tg.perm.block_prompt": {"uz": "Chat ID yoki @username:", "en": "Chat id or @username:",
                             "ru": "ID чата или @username:"},
    "tg.perm.unblock": {"uz": "Ochish", "en": "Unblock", "ru": "Открыть"},
    "tg.act.hint": {"uz": "Agent Telegram'da nima qilgani (eng yangisi tepada).",
                    "en": "What the agent did in Telegram (newest first).",
                    "ru": "Что агент делал в Telegram (новые сверху)."},
    "tg.act.time": {"uz": "Vaqt", "en": "Time", "ru": "Время"},
    "tg.act.chat": {"uz": "Chat", "en": "Chat", "ru": "Чат"},
    "tg.act.outcome": {"uz": "Natija", "en": "Outcome", "ru": "Итог"},
    "tg.act.detail": {"uz": "Tafsilot", "en": "Details", "ru": "Подробности"},
    "tg.act.count": {"uz": "Jami: {n}", "en": "Total: {n}", "ru": "Всего: {n}"},
    "tg.act.empty": {"uz": "Hozircha hech narsa yo'q.", "en": "Nothing yet.", "ru": "Пока ничего."},
    "tg.act.clear": {"uz": "Tozalash", "en": "Clear", "ru": "Очистить"},
    "tg.act.clear_confirm": {"uz": "Faoliyat ro'yxati o'chiriladi. Davom etasizmi?",
                             "en": "Clear the activity list?", "ru": "Очистить список действий?"},
    "tg.act.bot_ignored": {"uz": "Botga begona yozdi", "en": "Stranger wrote to the bot",
                           "ru": "Боту написал посторонний"},
    "tg.outcome.done": {"uz": "Bajarildi", "en": "Done", "ru": "Выполнено"},
    "tg.outcome.declined": {"uz": "Rad etildi", "en": "Declined", "ru": "Отклонено"},
    "tg.outcome.blocked": {"uz": "To'sildi", "en": "Blocked", "ru": "Заблокировано"},
    "tg.outcome.failed": {"uz": "Xato", "en": "Failed", "ru": "Ошибка"},
    # Bot
    "bot.hint": {
        "uz": "Bot orqali Dictator'ga telefoningizdan yozasiz. Bot yaratish: Telegram'da "
              "<a href='https://t.me/BotFather'>@BotFather</a> ni oching → <b>/newbot</b> yuboring → botga nom "
              "bering → «bot» bilan tugaydigan username tanlang → BotFather bergan tokenni shu yerga qo'ying. "
              "Bot faqat siz bilan gaplashadi: quyidagi kod bilan uni o'zingizga ulaysiz.",
        "en": "The bot lets you message Dictator from your phone. To create one, open "
              "<a href='https://t.me/BotFather'>@BotFather</a> in Telegram → send <b>/newbot</b> → pick a name and a "
              "username ending in \"bot\" → paste the token BotFather gives you here. The bot talks only to you: "
              "pair it with the code below.",
        "ru": "Через бота вы пишете Dictator с телефона. Создание: откройте в Telegram "
              "<a href='https://t.me/BotFather'>@BotFather</a> → отправьте <b>/newbot</b> → задайте имя и username, "
              "оканчивающийся на «bot» → вставьте сюда токен от BotFather. Бот общается только с вами: привяжите "
              "его кодом ниже."},
    "bot.state.off": {"uz": "Bot o'chiq", "en": "Bot is off", "ru": "Бот выключен"},
    "bot.state.validating": {"uz": "Token tekshirilmoqda…", "en": "Checking the token…",
                             "ru": "Проверка токена…"},
    "bot.state.polling": {"uz": "Bot ishlayapti", "en": "Bot is running", "ru": "Бот работает"},
    "bot.state.backoff": {"uz": "Ulanib bo'lmadi, qayta urinilmoqda", "en": "Couldn't connect, retrying",
                          "ru": "Не удалось подключиться, повтор"},
    "bot.state.failed": {"uz": "Bot to'xtadi", "en": "Bot stopped", "ru": "Бот остановлен"},
    "bot.no_token": {"uz": "Bot tokeni kiritilmagan", "en": "No bot token yet", "ru": "Токен бота не задан"},
    "bot.busy": {"uz": "javob yozmoqda", "en": "replying", "ru": "отвечает"},
    "bot.conflict": {"uz": "Shu token bilan boshqa dastur ham ishlayapti (bir vaqtda faqat bittasi mumkin).",
                     "en": "Another program is polling with this token (only one can at a time).",
                     "ru": "С этим токеном работает другая программа (одновременно можно только одной)."},
    "bot.token.title": {"uz": "Bot tokeni", "en": "Bot token", "ru": "Токен бота"},
    "bot.token.hint": {"uz": "Token parol kabi: uni hech kimga bermang. U shifrlangan holda saqlanadi.",
                       "en": "The token is like a password: don't share it. It is stored encrypted.",
                       "ru": "Токен — как пароль: никому его не передавайте. Он хранится в зашифрованном виде."},
    "bot.token.saved": {"uz": "Token saqlangan (shifrlangan)", "en": "Token saved (encrypted)",
                        "ru": "Токен сохранён (зашифрован)"},
    "bot.token.saved_note": {"uz": "Token saqlandi.", "en": "Token saved.", "ru": "Токен сохранён."},
    "bot.token.remove": {"uz": "Tokenni o'chirish", "en": "Remove token", "ru": "Удалить токен"},
    "bot.token.remove_confirm": {"uz": "Token va bot ulanishi o'chiriladi. Davom etasizmi?",
                                 "en": "Remove the token and the pairing?", "ru": "Удалить токен и привязку?"},
    "bot.token.removed": {"uz": "Token o'chirildi.", "en": "Token removed.", "ru": "Токен удалён."},
    "bot.enabled": {"uz": "Botni yoqish", "en": "Turn the bot on", "ru": "Включить бота"},
    "bot.pair.title": {"uz": "Botni o'zingizga ulash", "en": "Pair the bot with you", "ru": "Привязка бота"},
    "bot.pair.none": {"uz": "Bot hali hech kimga ulanmagan.", "en": "The bot isn't paired yet.",
                      "ru": "Бот ещё ни к кому не привязан."},
    "bot.pair.owner": {"uz": "Bot egasi: <b>{owner}</b>", "en": "Paired with <b>{owner}</b>",
                       "ru": "Владелец бота: <b>{owner}</b>"},
    "bot.pair.burned": {"uz": "Kod juda ko'p noto'g'ri kiritildi va bekor qilindi. Yangi kod oling.",
                        "en": "Too many wrong attempts cancelled the code. Get a new one.",
                        "ru": "Код отменён из-за неверных попыток. Получите новый."},
    "bot.pair.start": {"uz": "Ulash kodini olish", "en": "Get a pairing code", "ru": "Получить код привязки"},
    "bot.pair.instructions": {"uz": "Botingizga ({bot}) 10 daqiqa ichida <b>/pair {code}</b> deb yozing.",
                              "en": "Send <b>/pair {code}</b> to your bot ({bot}) within 10 minutes.",
                              "ru": "Отправьте <b>/pair {code}</b> своему боту ({bot}) в течение 10 минут."},
    "bot.pair.left": {"uz": "Qolgan vaqt: {time}", "en": "Time left: {time}", "ru": "Осталось: {time}"},
    "bot.pair.not_running": {"uz": "Kod ishlashi uchun bot yoqilgan bo'lishi kerak.",
                             "en": "The bot must be on for the code to work.",
                             "ru": "Чтобы код сработал, бот должен быть включён."},
    "bot.your_bot": {"uz": "botingiz", "en": "your bot", "ru": "ваш бот"},
    "bot.pair.cancel": {"uz": "Kodni bekor qilish", "en": "Cancel the code", "ru": "Отменить код"},
    "bot.pair.unpair": {"uz": "Ulanishni uzish", "en": "Unpair", "ru": "Отвязать"},
    "bot.pair.unpair_confirm": {"uz": "Bot egasidan uziladi. Davom etasizmi?",
                                "en": "Unpair the bot from its owner?", "ru": "Отвязать бота от владельца?"},
    "bot.pair.unpaired": {"uz": "Ulanish uzildi.", "en": "Unpaired.", "ru": "Бот отвязан."},
    "bot.webhook.text": {"uz": "Botda webhook o'rnatilgan ({url}), shuning uchun Dictator xabarlarni ololmaydi.",
                         "en": "The bot has a webhook ({url}), so Dictator can't receive messages.",
                         "ru": "У бота настроен webhook ({url}), поэтому Dictator не получает сообщения."},
    "bot.webhook.remove": {"uz": "Webhookni o'chirish", "en": "Remove the webhook", "ru": "Удалить webhook"},
    "bot.webhook.confirm": {"uz": "Webhook o'chirilsa, uni o'rnatgan boshqa xizmat xabar olmay qoladi. Davom "
                                  "etasizmi?",
                            "en": "Whatever set the webhook stops receiving messages. Remove it?",
                            "ru": "Сервис, установивший webhook, перестанет получать сообщения. Удалить?"},
    "bot.security.title": {"uz": "Botga yozgan begonalar", "en": "Strangers who wrote to the bot",
                           "ru": "Посторонние, писавшие боту"},
    "bot.security.hint": {"uz": "Bot ularga javob bermaydi; bu ro'yxat faqat siz bilishingiz uchun.",
                          "en": "The bot ignores them; this list is just for you to know.",
                          "ru": "Бот им не отвечает; список — только для вашего сведения."},
    "bot.security.who": {"uz": "Kim", "en": "Who", "ru": "Кто"},
    "bot.security.empty": {"uz": "Hech kim yo'q", "en": "Nobody", "ru": "Никого"},
    # Dictation
    "dict.hint": {
        "uz": "Tugmalar birikmasini bosib turing, gapiring — matn kursor turgan joyga yoziladi. Nutq shu "
              "kompyuterda (Whisper) matnga aylantiriladi.",
        "en": "Hold the shortcut and speak — the text is typed where the cursor is. Speech is transcribed on "
              "this PC (Whisper).",
        "ru": "Удерживайте сочетание клавиш и говорите — текст появится там, где курсор. Речь распознаётся на "
              "этом ПК (Whisper)."},
    "dict.enabled": {"uz": "Diktovkani yoqish", "en": "Turn dictation on", "ru": "Включить диктовку"},
    "dict.state.off": {"uz": "Diktovka o'chiq", "en": "Dictation is off", "ru": "Диктовка выключена"},
    "dict.last": {"uz": "Oxirgi matn", "en": "Last text", "ru": "Последний текст"},
    "dict.shortcut.title": {"uz": "Tugmalar va rejim", "en": "Shortcut and mode", "ru": "Клавиши и режим"},
    "dict.shortcut.label": {"uz": "Tugmalar birikmasi", "en": "Shortcut", "ru": "Сочетание клавиш"},
    "dict.shortcut.preset": {"uz": "Tayyorlaridan…", "en": "Presets…", "ru": "Готовые…"},
    "dict.shortcut.record": {"uz": "Yangisini yozib olish", "en": "Record a new one", "ru": "Записать новое"},
    "dict.shortcut.cancel": {"uz": "Bekor qilish", "en": "Cancel", "ru": "Отмена"},
    "dict.shortcut.recording": {"uz": "Yangi tugmalar birikmasini bosing (Esc — bekor qilish)…",
                                "en": "Press the new shortcut (Esc cancels)…",
                                "ru": "Нажмите новое сочетание (Esc — отмена)…"},
    "dict.shortcut.holding": {"uz": "Bosilgan: {keys} — qo'yib yuboring yoki tugma qo'shing",
                              "en": "Holding {keys} — release, or add a key",
                              "ru": "Нажато: {keys} — отпустите или добавьте клавишу"},
    "dict.shortcut.recorded": {"uz": "Yangi birikma: {keys}", "en": "New shortcut: {keys}",
                               "ru": "Новое сочетание: {keys}"},
    "dict.shortcut.cancelled": {"uz": "Bekor qilindi.", "en": "Cancelled.", "ru": "Отменено."},
    "dict.shortcut.timeout": {"uz": "Vaqt tugadi, birikma o'zgarmadi.",
                              "en": "Timed out; the shortcut didn't change.",
                              "ru": "Время вышло; сочетание не изменилось."},
    "dict.shortcut.need_on": {"uz": "Yozib olish uchun avval diktovkani yoqing (yoki tayyorlaridan tanlang).",
                              "en": "Turn dictation on to record (or pick a preset).",
                              "ru": "Чтобы записать, включите диктовку (или выберите готовое)."},
    "dict.mode": {"uz": "Rejim", "en": "Mode", "ru": "Режим"},
    "dict.mode.holdOrDoubleTap": {"uz": "Bosib turish yoki ikki marta bosish (qo'l bo'sh)",
                                  "en": "Hold, or double-tap for hands-free",
                                  "ru": "Удерживать или дважды нажать (без рук)"},
    "dict.mode.hold": {"uz": "Faqat bosib turish", "en": "Hold only", "ru": "Только удерживать"},
    "dict.mode.tap": {"uz": "Bir marta bosib yoqish / o'chirish", "en": "Tap to start / stop",
                      "ru": "Нажать для старта / остановки"},
    "dict.mode.doubleTap": {"uz": "Ikki marta bosish", "en": "Double-tap", "ru": "Двойное нажатие"},
    "dict.engine.title": {"uz": "Nutqni tanish", "en": "Speech recognition", "ru": "Распознавание речи"},
    "dict.engine": {"uz": "Usul", "en": "Engine", "ru": "Движок"},
    "dict.engine.automatic": {"uz": "Avtomatik", "en": "Automatic", "ru": "Автоматически"},
    "dict.engine.whisper": {"uz": "Whisper (shu kompyuterda)", "en": "Whisper (on this PC)",
                            "ru": "Whisper (на этом ПК)"},
    "dict.engine.external": {"uz": "Tashqi xizmat", "en": "External service", "ru": "Внешний сервис"},
    "dict.engine.native": {"uz": "Whisper.cpp (shu kompyuterda, ichki yordamchi)",
                           "en": "Whisper.cpp (on this PC, native helper)",
                           "ru": "Whisper.cpp (на этом ПК, встроенный помощник)"},
    "dict.model": {"uz": "Model hajmi", "en": "Model size", "ru": "Размер модели"},
    "dict.model.auto": {"uz": "Avtomatik (GPU'da katta, CPU'da small)",
                        "en": "Automatic (large on GPU, small on CPU)",
                        "ru": "Автоматически (большая на GPU, small на CPU)"},
    "dict.device": {"uz": "Qurilma", "en": "Device", "ru": "Устройство"},
    "dict.device.auto": {"uz": "Avtomatik", "en": "Automatic", "ru": "Автоматически"},
    "dict.device.cpu": {"uz": "Protsessor (CPU)", "en": "Processor (CPU)", "ru": "Процессор (CPU)"},
    "dict.device.cuda": {"uz": "Videokarta (CUDA)", "en": "Graphics card (CUDA)", "ru": "Видеокарта (CUDA)"},
    "dict.lang.main": {"uz": "Til", "en": "Language", "ru": "Язык"},
    "dict.lang.auto": {"uz": "Avtomatik aniqlash", "en": "Detect automatically",
                       "ru": "Определять автоматически"},
    "dict.lang.extra": {"uz": "Gapiradigan tillar", "en": "Languages you speak",
                        "ru": "Языки, на которых говорите"},
    "dict.lang.hint": {"uz": "Avtomatik aniqlash shu tillar orasidan tanlaydi.",
                       "en": "Automatic detection chooses among these languages.",
                       "ru": "Автоопределение выбирает среди этих языков."},
    "dict.paste.title": {"uz": "Matnni qo'yish", "en": "Inserting the text", "ru": "Вставка текста"},
    "dict.paste.restore": {"uz": "Qo'ygandan keyin buferni avvalgi holiga qaytarish",
                           "en": "Restore the clipboard after pasting",
                           "ru": "Восстанавливать буфер после вставки"},
    "dict.paste.copy_only": {"uz": "Faqat nusxalash (o'zim Ctrl+V bosaman)", "en": "Copy only (I press Ctrl+V)",
                             "ru": "Только копировать (нажму Ctrl+V сам)"},
    "dict.paste.live_preview": {"uz": "Gapirayotganda matnni oldindan ko'rsatish",
                                "en": "Show a live preview while I speak",
                                "ru": "Показывать текст во время речи"},
    "dict.paste.sounds": {"uz": "Boshlash / tugatish ovozlari", "en": "Start / stop sounds",
                          "ru": "Звуки начала / окончания"},
    "dict.paste.mute": {"uz": "Gapirganda boshqa ovozlarni o'chirish", "en": "Mute other audio while I speak",
                        "ru": "Приглушать другие звуки во время речи"},
    "dict.cleanup": {"uz": "Matnni model bilan tozalash", "en": "Clean up the text with the model",
                     "ru": "Очищать текст моделью"},
    "dict.cleanup.hint": {
        "uz": "Tinish belgilari, «ee»/«hmm» va takrorlarni model tuzatadi. Buning uchun matn tanlangan modelga "
              "yuboriladi; parol maydonlarida hech qachon ishlamaydi.",
        "en": "The model fixes punctuation, fillers and repeats. The text is sent to your chosen model for this; "
              "never in password fields.",
        "ru": "Модель исправляет пунктуацию, слова-паразиты и повторы. Для этого текст отправляется выбранной "
              "модели; в полях пароля — никогда."},
    "dict.hud": {"uz": "Indikator:", "en": "Indicator:", "ru": "Индикатор:"},
    "dict.hud.top": {"uz": "Ekran tepasida", "en": "Top of the screen", "ru": "Вверху экрана"},
    "dict.hud.bottom": {"uz": "Ekran pastida", "en": "Bottom of the screen", "ru": "Внизу экрана"},
    "dict.hud.hidden": {"uz": "Ko'rsatmaslik", "en": "Hidden", "ru": "Не показывать"},
    "dict.test.title": {"uz": "Mikrofon va sinov", "en": "Microphone and a test", "ru": "Микрофон и проверка"},
    "dict.mic.check": {"uz": "Mikrofonni tekshirish", "en": "Check the microphone", "ru": "Проверить микрофон"},
    "dict.mic.checking": {"uz": "Tekshirilmoqda (1 soniya)…", "en": "Checking (1 second)…",
                          "ru": "Проверка (1 секунда)…"},
    "dict.mic.open_settings": {"uz": "Windows sozlamalarini ochish", "en": "Open Windows settings",
                               "ru": "Открыть настройки Windows"},
    "dict.test.hint": {"uz": "«Sinab ko'rish» ni bosing, gapiring, so'ng «To'xtatish» ni bosing — matn shu "
                             "maydonga yoziladi.",
                       "en": "Press Try it, speak, then press Stop — the text lands in this box.",
                       "ru": "Нажмите «Попробовать», говорите, затем «Остановить» — текст появится в этом поле."},
    "dict.test.placeholder": {"uz": "Sinov matni shu yerga yoziladi", "en": "The test text appears here",
                              "ru": "Здесь появится тестовый текст"},
    "dict.test.start": {"uz": "Sinab ko'rish", "en": "Try it", "ru": "Попробовать"},
    "dict.test.stop": {"uz": "To'xtatish", "en": "Stop", "ru": "Остановить"},
    # Windows
    "win.hint": {"uz": "Agent Windows'da nimalarni qila olishi. «So'rash» — har safar sizdan ruxsat so'raladi.",
                 "en": "What the agent may do on Windows. Ask means it asks you every time.",
                 "ru": "Что агент может делать в Windows. «Спрашивать» — каждый раз спросит вас."},
    "win.perm.title": {"uz": "Agent amallari", "en": "Agent actions", "ru": "Действия агента"},
    "win.perm.enabled": {"uz": "Agent Windows amallaridan foydalana oladi",
                         "en": "The agent may use Windows actions",
                         "ru": "Агент может использовать действия Windows"},
    "win.perm.data_drives": {"uz": "Boshqa disklardagi fayllarga ham ruxsat (D:\\ va h.k.)",
                             "en": "Also allow files on other drives (D:\\ etc.)",
                             "ru": "Разрешить файлы и на других дисках (D:\\ и т. д.)"},
    "win.perm.reset": {"uz": "Standart holatga qaytarish", "en": "Reset to defaults", "ru": "Сбросить"},
    "win.perm.reset_confirm": {"uz": "Barcha qoidalar standart holatga qaytariladi. Davom etasizmi?",
                               "en": "Reset all rules to their defaults?", "ru": "Сбросить все правила?"},
    "win.script.show_notification": {"uz": "Bildirishnoma ko'rsatish", "en": "Show a notification",
                                     "ru": "Показать уведомление"},
    "win.script.set_volume": {"uz": "Ovoz balandligini o'zgartirish", "en": "Change the volume",
                              "ru": "Изменить громкость"},
    "win.script.add_reminder": {"uz": "Eslatma qo'shish", "en": "Add a reminder", "ru": "Добавить напоминание"},
    "win.script.create_note": {"uz": "Qayd yaratish", "en": "Create a note", "ru": "Создать заметку"},
    "win.script.today_events": {"uz": "Bugungi tadbirlarni o'qish", "en": "Read today's events",
                                "ru": "Прочитать события на сегодня"},
    "win.script.open_link": {"uz": "Havolani ochish", "en": "Open a link", "ru": "Открыть ссылку"},
    "win.script.run_powershell": {"uz": "PowerShell buyruqlari", "en": "PowerShell commands",
                                  "ru": "Команды PowerShell"},
    "win.script.inspect_windows_apps": {"uz": "Ilovalar oynalarini ko'rish", "en": "Look at app windows",
                                        "ru": "Смотреть окна приложений"},
    "win.script.operate_windows_apps": {"uz": "Ilovalarni boshqarish (bosish, yozish)",
                                        "en": "Operate apps (click, type)",
                                        "ru": "Управлять приложениями (нажатия, ввод)"},
    "win.system.title": {"uz": "Tizim", "en": "System", "ru": "Система"},
    "win.login": {"uz": "Windows'ga kirganda Dictator'ni ochish", "en": "Open Dictator when I sign in to Windows",
                  "ru": "Открывать Dictator при входе в Windows"},
    "win.login.blocked": {"uz": "Windows sozlamalarida o'chirilgan. <a href='#'>Ishga tushish sozlamalarini "
                                "ochish</a>",
                          "en": "Turned off in Windows settings. <a href='#'>Open Startup apps</a>",
                          "ru": "Отключено в настройках Windows. <a href='#'>Открыть автозагрузку</a>"},
    "win.keep_awake": {"uz": "Kompyuterni uyquga ketkazmaslik", "en": "Keep the PC awake",
                       "ru": "Не давать компьютеру засыпать"},
    "win.keep_awake.hint": {"uz": "Agent telefoningizdan kelgan xabarlarga javob bera olishi uchun.",
                            "en": "So the agent can answer messages from your phone.",
                            "ru": "Чтобы агент мог отвечать на сообщения с телефона."},
    "win.toast.test": {"uz": "Sinov bildirishnomasi", "en": "Test notification", "ru": "Тестовое уведомление"},
    "win.toast.text": {"uz": "Bildirishnomalar ishlayapti.", "en": "Notifications work.",
                       "ru": "Уведомления работают."},
    "win.toast.sent": {"uz": "Bildirishnoma yuborildi.", "en": "Notification sent.",
                       "ru": "Уведомление отправлено."},
    "win.toast.failed": {"uz": "Bildirishnoma ko'rsatilmadi: {error}", "en": "Couldn't show it: {error}",
                         "ru": "Не удалось показать: {error}"},
    "win.forget_apps": {"uz": "Ruxsat berilgan ilovalarni unutish", "en": "Forget approved apps",
                        "ru": "Забыть разрешённые приложения"},
    "win.forget_apps.done": {"uz": "Agent ilovalardan foydalanishdan oldin yana so'raydi.",
                             "en": "The agent will ask again before using apps.",
                             "ru": "Агент снова спросит перед использованием приложений."},
    # Memory
    "mem.hint": {"uz": "Dictator siz haqingizda eslab qolgan narsalar. Barcha chatlar va agentlar shu xotiradan "
                       "foydalanadi; u faqat shu kompyuterda saqlanadi.",
                 "en": "What Dictator remembers about you. All chats and agents share this memory; it stays on "
                       "this PC.",
                 "ru": "Что Dictator помнит о вас. Эту память используют все чаты и агенты; она хранится на "
                       "этом ПК."},
    "mem.search": {"uz": "Qidirish…", "en": "Search…", "ru": "Поиск…"},
    "mem.text": {"uz": "Matn", "en": "Text", "ru": "Текст"},
    "mem.kind": {"uz": "Turi", "en": "Kind", "ru": "Тип"},
    "mem.source": {"uz": "Manba", "en": "Source", "ru": "Источник"},
    "mem.updated": {"uz": "Yangilangan", "en": "Updated", "ru": "Обновлено"},
    "mem.kind.all": {"uz": "Hammasi", "en": "All", "ru": "Все"},
    "mem.kind.profile": {"uz": "Profil", "en": "Profile", "ru": "Профиль"},
    "mem.kind.preference": {"uz": "Afzallik", "en": "Preference", "ru": "Предпочтение"},
    "mem.kind.person": {"uz": "Odam", "en": "Person", "ru": "Человек"},
    "mem.kind.project": {"uz": "Loyiha", "en": "Project", "ru": "Проект"},
    "mem.kind.routine": {"uz": "Odat", "en": "Routine", "ru": "Привычка"},
    "mem.kind.fact": {"uz": "Fakt", "en": "Fact", "ru": "Факт"},
    "mem.add": {"uz": "Yangi xotira", "en": "New memory", "ru": "Новая запись"},
    "mem.edit": {"uz": "Tahrirlash", "en": "Edit", "ru": "Изменить"},
    "mem.forget": {"uz": "Unutish", "en": "Forget", "ru": "Забыть"},
    "mem.forget_confirm": {"uz": "Unutilsinmi?\n\n{text}", "en": "Forget this?\n\n{text}",
                           "ru": "Забыть?\n\n{text}"},
    "mem.forgotten": {"uz": "Unutildi.", "en": "Forgotten.", "ru": "Забыто."},
    "mem.select_first": {"uz": "Avval ro'yxatdan birini tanlang.", "en": "Select an item first.",
                         "ru": "Сначала выберите запись."},
    "mem.clear": {"uz": "Hammasini o'chirish", "en": "Clear all", "ru": "Очистить всё"},
    "mem.clear_confirm": {"uz": "Butun xotira (suhbatlar tarixi ham) o'chiriladi va qaytarib bo'lmaydi. Davom "
                                "etasizmi?",
                          "en": "All memory (including conversation history) is deleted for good. Continue?",
                          "ru": "Вся память (включая историю разговоров) будет удалена безвозвратно. Продолжить?"},
    "mem.cleared": {"uz": "Xotira tozalandi.", "en": "Memory cleared.", "ru": "Память очищена."},
    "mem.count": {"uz": "{n} ta", "en": "{n} items", "ru": "{n} шт."},
    "mem.settings": {"uz": "Sozlamalar", "en": "Settings", "ru": "Настройки"},
    "mem.model": {"uz": "Ma'no bo'yicha qidirish modeli", "en": "Semantic search model",
                  "ru": "Модель смыслового поиска"},
    "mem.model.placeholder": {"uz": "bo'sh — avtomatik; «off» — o'chirish",
                              "en": "empty — automatic; \"off\" — off",
                              "ru": "пусто — автоматически; «off» — выключить"},
    "mem.stats": {"uz": "{items} ta xotira, {turns} ta suhbat bo'lagi, {vectors} ta vektor. {semantic} "
                        "Oxirgi ko'rib chiqish: {review}.",
                  "en": "{items} memories, {turns} conversation turns, {vectors} vectors. {semantic} "
                        "Last review: {review}.",
                  "ru": "{items} записей, {turns} реплик, {vectors} векторов. {semantic} "
                        "Последний обзор: {review}."},
    "mem.semantic.on": {"uz": "Ma'no bo'yicha qidirish yoqilgan ({model}).", "en": "Semantic search on ({model}).",
                        "ru": "Смысловой поиск включён ({model})."},
    "mem.semantic.off": {"uz": "Ma'no bo'yicha qidirish o'chiq.", "en": "Semantic search off.",
                         "ru": "Смысловой поиск выключен."},
    "mem.never": {"uz": "hali bo'lmagan", "en": "never", "ru": "ещё не было"},
    "mem.deep.paused": {"uz": "Chuqur xotirani to'xtatib turish", "en": "Pause deep memory",
                        "ru": "Приостановить глубокую память"},
    "mem.deep.none": {"uz": "Chuqur xotira (Hindsight) sozlanmagan.", "en": "Deep memory (Hindsight) isn't set up.",
                      "ru": "Глубокая память (Hindsight) не настроена."},
    "mem.deep.check": {"uz": "Chuqur xotira holati", "en": "Deep memory status",
                       "ru": "Состояние глубокой памяти"},
    "mem.deep.checking": {"uz": "Tekshirilmoqda…", "en": "Checking…", "ru": "Проверка…"},
    "mem.deep.running": {"uz": "ishlayapti", "en": "running", "ru": "работает"},
    "mem.deep.stopped": {"uz": "ishlamayapti", "en": "not running", "ru": "не работает"},
    "mem.deep.status": {"uz": "Chuqur xotira {state}: {facts} fakt, {observations} kuzatuv, {pending} ta "
                              "yuborilmagan suhbat.",
                        "en": "Deep memory {state}: {facts} facts, {observations} observations, {pending} turns "
                              "not synced yet.",
                        "ru": "Глубокая память {state}: {facts} фактов, {observations} наблюдений, {pending} "
                              "реплик ждут синхронизации."},
    "mem.deep.last_sync": {"uz": "oxirgi sinxron: {when}", "en": "last sync {when}",
                           "ru": "синхронизация: {when}"},
    "mem.review": {"uz": "Hozir ko'rib chiqish", "en": "Review now", "ru": "Пересмотреть сейчас"},
    "mem.review.running": {"uz": "Agent xotirani ko'rib chiqmoqda…", "en": "The agent is reviewing the memory…",
                           "ru": "Агент пересматривает память…"},
    "mem.review.done": {"uz": "Ko'rib chiqildi: {n} ta o'zgarish.", "en": "Reviewed: {n} changes.",
                        "ru": "Готово: {n} изменений."},
})

# messenger-style window
STRINGS.update({
    "chat.today": {"uz": "Bugun", "en": "Today", "ru": "Сегодня"},
    "chat.yesterday": {"uz": "Kecha", "en": "Yesterday", "ru": "Вчера"},
    "chat.copy": {"uz": "Matndan nusxa olish", "en": "Copy Text", "ru": "Копировать текст"},
    "chat.down": {"uz": "Pastga", "en": "Scroll to bottom", "ru": "Вниз"},
    "chat.more": {"uz": "Boshqa", "en": "More", "ru": "Ещё"},
    "chat.empty.title": {"uz": "Hali xabarlar yo'q…", "en": "No messages here yet…", "ru": "Здесь пока нет сообщений…"},
    "chat.empty.text": {"uz": "Dictator'ga vazifa yozing yoki fayl tashlang.",
                        "en": "Write Dictator a task or drop a file here.",
                        "ru": "Напишите Dictator задачу или перетащите файл."},
    "chat.files": {"uz": "{n} ta fayl biriktirildi", "en": "{n} file(s) attached", "ru": "Прикреплено файлов: {n}"},
    "chat.online": {"uz": "onlayn", "en": "online", "ru": "в сети"},
    "chat.typing": {"uz": "yozmoqda…", "en": "typing…", "ru": "печатает…"},
    "chat.stopped": {"uz": "to'xtatildi", "en": "stopped", "ru": "остановлено"},
    "search.placeholder": {"uz": "Qidirish", "en": "Search", "ru": "Поиск"},
    "menu.title": {"uz": "Menyu", "en": "Menu", "ru": "Меню"},
    "menu.night": {"uz": "Tungi rejim", "en": "Night Mode", "ru": "Ночной режим"},
    "menu.language": {"uz": "Til", "en": "Language", "ru": "Язык"},
    "lang.uz": {"uz": "O'zbekcha", "en": "Uzbek", "ru": "Узбекский"},
    "lang.en": {"uz": "Inglizcha", "en": "English", "ru": "Английский"},
    "lang.ru": {"uz": "Ruscha", "en": "Russian", "ru": "Русский"},
    "lang.restart": {"uz": "Til Dictator qayta ochilganda o'zgaradi.",
                     "en": "The language changes when Dictator is reopened.",
                     "ru": "Язык сменится после перезапуска Dictator."},
    "home.steps": {"uz": "Sozlash bosqichlari", "en": "Setup steps", "ru": "Шаги настройки"},
    "model.section": {"uz": "Til modeli", "en": "Language model", "ru": "Языковая модель"},
    "agent.options": {"uz": "Imkoniyatlar", "en": "Options", "ru": "Параметры"},
    "agent.reopen_for_mode": {"uz": "(Rejim almashishi uchun Dictator'ni qayta oching.)",
                              "en": "(Reopen Dictator to switch the mode.)",
                              "ru": "(Перезапустите Dictator, чтобы сменить режим.)"},
    "about.version": {"uz": "Versiya", "en": "Version", "ru": "Версия"},
    "about.data": {"uz": "Ma'lumotlar papkasi", "en": "Data folder", "ru": "Папка данных"},
    "sub.model.none": {"uz": "Model tanlanmagan", "en": "No model chosen", "ru": "Модель не выбрана"},
    "sub.bot.none": {"uz": "Bot ulanmagan", "en": "No bot connected", "ru": "Бот не подключён"},
    "sub.bot.paired": {"uz": "bog'langan", "en": "paired", "ru": "привязан"},
    "sub.dictation": {"uz": "Ovozni matnga aylantirish", "en": "Voice to text", "ru": "Голос в текст"},
    "sub.windows": {"uz": "Agent kompyuterni qanday boshqaradi", "en": "How the agent controls this PC",
                    "ru": "Как агент управляет компьютером"},
    "sub.memory": {"uz": "Agent siz haqingizda nimani eslaydi", "en": "What the agent remembers about you",
                   "ru": "Что агент помнит о вас"},
    "sub.secrets": {"uz": "{n} ta kalit", "en": "{n} secret(s)", "ru": "Ключей: {n}"},
    "sub.activity": {"uz": "Hodisalar jurnali", "en": "Event log", "ru": "Журнал событий"},
    "sub.about": {"uz": "Versiya va ma'lumotlar", "en": "Version and data", "ru": "Версия и данные"},
})

# chats and scheduled tasks
STRINGS.update({
    "btn.cancel": {"uz": "Bekor qilish", "en": "Cancel", "ru": "Отмена"},
    "chat.new_title": {"uz": "Yangi suhbat", "en": "New chat", "ru": "Новый чат"},
    "chat.delete": {"uz": "Suhbatni o'chirish", "en": "Delete chat", "ru": "Удалить чат"},
    "chat.delete.confirm": {"uz": "Bu suhbat va uning tarixi butunlay o'chiriladi. Davom etasizmi?",
                            "en": "This chat and its history will be deleted for good. Continue?",
                            "ru": "Чат и его история будут удалены навсегда. Продолжить?"},
    "weekday.0": {"uz": "Du", "en": "Mon", "ru": "Пн"},
    "weekday.1": {"uz": "Se", "en": "Tue", "ru": "Вт"},
    "weekday.2": {"uz": "Ch", "en": "Wed", "ru": "Ср"},
    "weekday.3": {"uz": "Pa", "en": "Thu", "ru": "Чт"},
    "weekday.4": {"uz": "Ju", "en": "Fri", "ru": "Пт"},
    "weekday.5": {"uz": "Sh", "en": "Sat", "ru": "Сб"},
    "weekday.6": {"uz": "Ya", "en": "Sun", "ru": "Вс"},
    "page.schedules": {"uz": "Rejalashtirilgan vazifalar", "en": "Scheduled tasks", "ru": "Запланированные задачи"},
    "sub.schedules": {"uz": "{n} ta faol vazifa", "en": "{n} active task(s)", "ru": "Активных задач: {n}"},
    "sub.schedules.none": {"uz": "Vazifa yo'q — qo'shing", "en": "No tasks yet", "ru": "Задач пока нет"},
    "sched.hint": {"uz": "Agent belgilangan vaqtda o'zi ishlaydi va natijani tanlangan chatga yozadi. Chatda ham "
                         "so'rashingiz mumkin: «har kuni 9:00 da ob-havoni ayt».",
                   "en": "The agent runs on its own at the set time and posts the result to the chosen chat. You can "
                         "also ask in a chat: \"every day at 9:00 tell me the weather\".",
                   "ru": "Агент сам выполнит задачу в назначенное время и напишет результат в выбранный чат. Можно "
                         "попросить и в чате: «каждый день в 9:00 говори погоду»."},
    "sched.empty": {"uz": "Hali rejalashtirilgan vazifa yo'q", "en": "No scheduled tasks yet",
                    "ru": "Запланированных задач пока нет"},
    "sched.new": {"uz": "Yangi vazifa", "en": "New task", "ru": "Новая задача"},
    "sched.edit": {"uz": "Tahrirlash", "en": "Edit", "ru": "Изменить"},
    "sched.pause": {"uz": "Pauza", "en": "Pause", "ru": "Пауза"},
    "sched.resume": {"uz": "Davom ettirish", "en": "Resume", "ru": "Возобновить"},
    "sched.run_now": {"uz": "Hozir bajarish", "en": "Run now", "ru": "Выполнить сейчас"},
    "sched.run_soon": {"uz": "15 soniya ichida bajariladi (agent ishlayotgan bo'lsa).",
                       "en": "Runs within 15 seconds (while the agent is running).",
                       "ru": "Запустится в течение 15 секунд (если агент работает)."},
    "sched.added": {"uz": "Qo'shildi. Birinchi bajarilish: {when}", "en": "Added. First run: {when}",
                    "ru": "Добавлено. Первый запуск: {when}"},
    "sched.saved": {"uz": "Saqlandi.", "en": "Saved.", "ru": "Сохранено."},
    "sched.remove_confirm": {"uz": "«{title}» vazifasi o'chirilsinmi?", "en": "Delete the task \"{title}\"?",
                             "ru": "Удалить задачу «{title}»?"},
    "sched.need_fields": {"uz": "Nomi va vazifa matnini yozing.", "en": "Enter a name and what to do.",
                          "ru": "Укажите название и что сделать."},
    "sched.agent_off": {"uz": "Agent to'xtatilgan: vazifalar u ishga tushgandan keyin bajariladi.",
                        "en": "The agent is stopped: tasks run once it is started.",
                        "ru": "Агент остановлен: задачи выполнятся после его запуска."},
    "sched.name": {"uz": "Nomi", "en": "Name", "ru": "Название"},
    "sched.name.hint": {"uz": "Masalan: Ertalabki hisobot", "en": "e.g. Morning report", "ru": "Напр.: Утренний отчёт"},
    "sched.prompt": {"uz": "Nima qilsin", "en": "What to do", "ru": "Что сделать"},
    "sched.prompt.hint": {"uz": "Masalan: Telegram'dagi o'qilmagan xabarlarni ko'rib chiq va muhimlarini qisqacha yoz",
                          "en": "e.g. Check unread Telegram messages and summarise the important ones",
                          "ru": "Напр.: Просмотри непрочитанные в Telegram и кратко перескажи важное"},
    "sched.when": {"uz": "Birinchi marta", "en": "First run", "ru": "Первый запуск"},
    "sched.repeat": {"uz": "Takrorlash", "en": "Repeat", "ru": "Повтор"},
    "sched.target": {"uz": "Natija qayerga", "en": "Post result to", "ru": "Куда писать результат"},
    "sched.min": {"uz": "daqiqa", "en": "min", "ru": "мин"},
    "sched.once": {"uz": "Bir marta", "en": "Once", "ru": "Один раз"},
    "sched.hourly": {"uz": "Har soat", "en": "Every hour", "ru": "Каждый час"},
    "sched.daily": {"uz": "Har kuni", "en": "Every day", "ru": "Каждый день"},
    "sched.weekly": {"uz": "Har hafta", "en": "Every week", "ru": "Каждую неделю"},
    "sched.every": {"uz": "Har N daqiqada", "en": "Every N minutes", "ru": "Каждые N минут"},
    "sched.every_days": {"uz": "Har {n} kunda", "en": "Every {n} days", "ru": "Каждые {n} дн."},
    "sched.every_hours": {"uz": "Har {n} soatda", "en": "Every {n} hours", "ru": "Каждые {n} ч."},
    "sched.every_minutes": {"uz": "Har {n} daqiqada", "en": "Every {n} min", "ru": "Каждые {n} мин."},
    "sched.watch_every": {"uz": "Kuzatuv, {n} daq.", "en": "Watch, {n} min", "ru": "Наблюдение, {n} мин."},
    "sched.acts_tip": {"uz": "⚡ Bu kuzatuv yangi xabarlarda ko‘rsatmangizni o‘zi bajaradi va natijani yuboradi.",
                       "en": "⚡ This watch carries out your instructions on new messages by itself and reports back.",
                       "ru": "⚡ Это наблюдение само выполняет ваши инструкции для новых сообщений и присылает отчёт."},
    "sched.stop_acting": {"uz": "Faqat xabar bersin", "en": "Only report", "ru": "Только сообщать"},
    "sched.stopped_acting": {"uz": "Kuzatuv endi faqat xabar beradi, o‘zi amal bajarmaydi.",
                             "en": "The watch only reports now; it no longer acts by itself.",
                             "ru": "Наблюдение теперь только сообщает и больше не действует само."},
    "sched.active": {"uz": "Faol", "en": "Active", "ru": "Активна"},
    "sched.paused": {"uz": "Pauzada", "en": "Paused", "ru": "На паузе"},
    "sched.last": {"uz": "Oxirgi natija", "en": "Last result", "ru": "Последний результат"},
    "sched.col.name": {"uz": "Vazifa", "en": "Task", "ru": "Задача"},
    "sched.col.next": {"uz": "Keyingisi", "en": "Next", "ru": "Следующий"},
    "sched.col.repeat": {"uz": "Takror", "en": "Repeat", "ru": "Повтор"},
    "sched.col.state": {"uz": "Holat", "en": "State", "ru": "Статус"},
    "sched.col.runs": {"uz": "Marta", "en": "Runs", "ru": "Раз"},
})

# Chrome for the agent, approvals from the phone
STRINGS.update({
    "win.chrome.title": {"uz": "Chrome brauzer", "en": "Chrome browser", "ru": "Браузер Chrome"},
    "win.chrome.hint": {"uz": "Agent kompyuteringizdagi Chrome'da internetda o'zi ishlaydi: saytlarni ochadi, bosadi, "
                              "yozadi, formalarni to'ldiradi, skrinshot oladi. Chrome'ingizda Playwright Extension "
                              "bo'lsa, agent o'sha Chrome'da (siz kirgan saytlar bilan) alohida «Dictator» tab guruhida "
                              "ishlaydi va boshqa tablaringizga tegmaydi. Kengaytma bo'lmasa — Dictator'ning alohida "
                              "profili yoki inkognito oyna. Chrome bo'lmasa, Microsoft Edge ishlatiladi. Telegram "
                              "kuzatuvlari begonalar yuborgan havolalarni doim alohida oynada ochadi.",
                        "en": "The agent works on the web in Chrome on this PC: opens sites, clicks, types, fills forms, "
                              "takes screenshots. With the Playwright Extension in your Chrome it works in that Chrome "
                              "(where you are signed in), in its own \"Dictator\" tab group, and never touches your "
                              "other tabs. Without the extension it uses Dictator's own profile or an incognito window. "
                              "Without Chrome, Microsoft Edge is used. Telegram watches always open links other people "
                              "posted in a separate window.",
                        "ru": "Агент сам работает в интернете в Chrome на этом компьютере: открывает сайты, нажимает, "
                              "печатает, заполняет формы, делает скриншоты. Если в вашем Chrome есть Playwright "
                              "Extension, агент работает в нём (там, где вы вошли в аккаунты) в отдельной группе "
                              "вкладок «Dictator» и не трогает другие вкладки. Без расширения — отдельный профиль "
                              "Dictator или окно инкогнито. Без Chrome используется Microsoft Edge. Наблюдения в "
                              "Telegram всегда открывают чужие ссылки в отдельном окне."},
    "win.chrome.enable": {"uz": "Agent Chrome'dan foydalansin", "en": "Let the agent use Chrome",
                          "ru": "Разрешить агенту Chrome"},
    "win.chrome.test": {"uz": "Tekshirish", "en": "Test", "ru": "Проверить"},
    "win.chrome.testing": {"uz": "Chrome ulagichi ishga tushirilmoqda… (birinchi marta 1 daqiqagacha)",
                           "en": "Starting the Chrome connector… (up to a minute the first time)",
                           "ru": "Запуск коннектора Chrome… (в первый раз до минуты)"},
    "win.chrome.ready": {"uz": "Tayyor: agentda {n} ta brauzer vositasi bor.", "en": "Ready: the agent has {n} "
                         "browser tools.", "ru": "Готово: у агента {n} инструментов браузера."},
    "win.chrome.failed": {"uz": "Ishga tushmadi: {error}", "en": "Didn't start: {error}", "ru": "Не запустился: {error}"},
    "win.chrome.on": {"uz": "Yoqildi. Agentga chatda «Chrome'da … och» deb yozing.",
                      "en": "On. Ask the agent in a chat: \"open … in Chrome\".",
                      "ru": "Включено. Попросите агента в чате: «открой … в Chrome»."},
    "win.chrome.off": {"uz": "O'chirildi.", "en": "Off.", "ru": "Выключено."},
    "win.chrome.missing": {"uz": "Topilmadi: {what}. O'rnating, keyin qayta yoqing.",
                           "en": "Not found: {what}. Install it, then turn this on again.",
                           "ru": "Не найдено: {what}. Установите и включите снова."},
    "win.chrome.mode": {"uz": "Qaysi brauzer:", "en": "Which browser:", "ru": "Какой браузер:"},
    "win.chrome.mode.auto": {"uz": "O'z Chrome'im (bo'lmasa — Dictator profili)",
                             "en": "My own Chrome (else Dictator's profile)",
                             "ru": "Мой Chrome (иначе — профиль Dictator)"},
    "win.chrome.mode.auto-incognito": {"uz": "O'z Chrome'im (bo'lmasa — inkognito oyna)",
                                       "en": "My own Chrome (else an incognito window)",
                                       "ru": "Мой Chrome (иначе — окно инкогнито)"},
    "win.chrome.mode.profile": {"uz": "Doim Dictator profili", "en": "Always Dictator's profile",
                                "ru": "Всегда профиль Dictator"},
    "win.chrome.mode.incognito": {"uz": "Doim inkognito oyna", "en": "Always an incognito window",
                                  "ru": "Всегда окно инкогнито"},
    "win.chrome.where.own": {"uz": "Hozir: sizning {browser}'ingiz («{profile}» profili). Agent faqat «{group}» "
                                   "guruhidagi tablarda ishlaydi — boshqa tablaringizni ko'rmaydi va ularga tegmaydi. "
                                   "Yuklab olingan fayllar Downloads papkangizga tushadi.",
                             "en": "Now: your own {browser} (profile \"{profile}\"). The agent works only in the tabs "
                                   "of its \"{group}\" group — it can't see or touch your other tabs. Downloads land in "
                                   "your Downloads folder.",
                             "ru": "Сейчас: ваш {browser} (профиль «{profile}»). Агент работает только во вкладках "
                                   "группы «{group}» — другие вкладки он не видит и не трогает. Загрузки попадают в "
                                   "вашу папку «Загрузки»."},
    "win.chrome.where.profile": {"uz": "Hozir: Dictator'ning alohida {browser} profili — asosiy profilingizga "
                                       "tegmaydi; saytga kirish kerak bo'lsa, o'sha oynada bir marta o'zingiz kirasiz.",
                                 "en": "Now: Dictator's own {browser} profile — not your main one; if a site needs a "
                                       "sign-in, sign in once in that window.",
                                 "ru": "Сейчас: отдельный профиль {browser} для Dictator — не ваш основной; если сайт "
                                       "требует входа, войдите один раз в этом окне."},
    "win.chrome.where.incognito": {"uz": "Hozir: alohida inkognito {browser} oynasi — yopilgach hech narsa "
                                         "saqlanmaydi.",
                                   "en": "Now: a separate incognito {browser} window — nothing is kept after it "
                                         "closes.",
                                   "ru": "Сейчас: отдельное окно {browser} в режиме инкогнито — после закрытия "
                                         "ничего не сохраняется."},
    "win.chrome.why.no_extension": {"uz": "Agent o'z Chrome'ingizda ishlashi uchun unga Playwright Extension "
                                          "kengaytmasini o'rnating.",
                                    "en": "To let the agent work in your own Chrome, install the Playwright Extension "
                                          "there.",
                                    "ru": "Чтобы агент работал в вашем Chrome, установите в него Playwright "
                                          "Extension."},
    "win.chrome.why.failed": {"uz": "O'z Chrome'ingizga ulanib bo'lmadi ({error}), shuning uchun hozircha shu "
                                    "oynada ishlaydi.",
                              "en": "Your own Chrome couldn't be reached ({error}), so it works there for now.",
                              "ru": "Не удалось подключиться к вашему Chrome ({error}), поэтому пока работает "
                                    "там."},
    "win.chrome.store": {"uz": "Kengaytmani o'rnatish…", "en": "Install the extension…",
                         "ru": "Установить расширение…"},
    "win.chrome.store.next": {"uz": "Chrome Web Store ochildi: «Add to Chrome»ni bosing, keyin «Tekshirish».",
                              "en": "Chrome Web Store is open: click \"Add to Chrome\", then Test.",
                              "ru": "Открыт Chrome Web Store: нажмите «Установить», затем «Проверить»."},
    "win.chrome.retry": {"uz": "O'z Chrome'imni qayta sinash", "en": "Try my own Chrome again",
                         "ru": "Снова попробовать мой Chrome"},
    "win.chrome.token.hint": {"uz": "Token (ixtiyoriy): Chrome'da Playwright Extension belgisini bosing va «Manage "
                                    "clients» sahifasidagi PLAYWRIGHT_MCP_EXTENSION_TOKEN qiymatini shu yerga "
                                    "qo'ying. Shunda har ulanishda «Allow» bosish shart bo'lmaydi. Token Windows "
                                    "himoyasida saqlanadi, agent uni ko'rmaydi.",
                              "en": "Token (optional): click the Playwright Extension icon in Chrome and paste the "
                                    "PLAYWRIGHT_MCP_EXTENSION_TOKEN value from its \"Manage clients\" page here. Then "
                                    "you don't have to click Allow for each connection. The token is kept protected "
                                    "by Windows; the agent never sees it.",
                              "ru": "Токен (необязательно): нажмите значок Playwright Extension в Chrome и вставьте "
                                    "сюда значение PLAYWRIGHT_MCP_EXTENSION_TOKEN со страницы «Manage clients». "
                                    "Тогда не нужно нажимать Allow при каждом подключении. Токен хранится под "
                                    "защитой Windows, агент его не видит."},
    "win.chrome.token.placeholder": {"uz": "Kengaytma tokeni", "en": "Extension token", "ru": "Токен расширения"},
    "win.chrome.token.saved": {"uz": "Token saqlangan (almashtirish uchun yangisini qo'ying)",
                               "en": "Token saved (paste a new one to replace it)",
                               "ru": "Токен сохранён (вставьте новый, чтобы заменить)"},
    "win.chrome.token.clear": {"uz": "Tokenni o'chirish", "en": "Remove token", "ru": "Удалить токен"},
    "win.chrome.token.ok": {"uz": "Token saqlandi.", "en": "Token saved.", "ru": "Токен сохранён."},
    "win.chrome.token.cleared": {"uz": "Token o'chirildi: endi har ulanishda Chrome «Allow» so'raydi.",
                                 "en": "Token removed: Chrome will ask to Allow each connection.",
                                 "ru": "Токен удалён: Chrome будет спрашивать Allow при каждом подключении."},
    "bot.approve.title": {"uz": "Telefondan tasdiqlash", "en": "Approve from the phone", "ru": "Подтверждение с телефона"},
    "bot.approve.hint": {"uz": "Odatda faqat xabar yuborish kabi so'rovlarni botda tasdiqlash mumkin; qolganlari "
                               "(PowerShell, Windows ilovalari, Chrome, skriptlar, yangi serverlar) faqat kompyuterda. "
                               "Yoqsangiz, ular ham botga ✅/✖️ tugmali xabar bo'lib keladi. Xavfsizlik sozlamalarini "
                               "bo'shatish baribir faqat kompyuterda.",
                         "en": "Normally only requests like sending a message can be approved in the bot; the rest "
                               "(PowerShell, Windows apps, Chrome, scripts, new servers) only on the computer. Turn "
                               "this on to get those in the bot too, with ✅/✖️ buttons. Loosening security settings "
                               "still stays on the computer.",
                         "ru": "Обычно в боте можно подтверждать только запросы вроде отправки сообщений; остальное "
                               "(PowerShell, приложения Windows, Chrome, скрипты, новые серверы) — только на компьютере. "
                               "Включите, чтобы они тоже приходили в бот с кнопками ✅/✖️. Ослабление настроек "
                               "безопасности всё равно только на компьютере."},
    "bot.approve.all": {"uz": "Barcha tasdiqlashlarni telefondan berish", "en": "Answer every approval from the phone",
                        "ru": "Отвечать на все запросы с телефона"},
    "bot.approve.confirm": {"uz": "Telegram akkauntingizga kirgan odam ham bu tasdiqlashlarni bosa oladi. Telefoningiz "
                                  "va Telegram'ingiz himoyalangan bo'lsa, yoqing. Davom etasizmi?",
                            "en": "Anyone who gets into your Telegram account could tap these approvals too. Turn it "
                                  "on if your phone and Telegram are protected. Continue?",
                            "ru": "Тот, кто получит доступ к вашему Telegram, тоже сможет нажимать эти подтверждения. "
                                  "Включайте, если телефон и Telegram защищены. Продолжить?"},
})

# bypass permissions
STRINGS.update({
    "bypass.title": {"uz": "Bypass permissions", "en": "Bypass permissions", "ru": "Bypass permissions"},
    "bypass.toggle": {"uz": "Hech narsani so'ramasdan bajarsin", "en": "Do everything without asking",
                      "ru": "Выполнять всё без вопросов"},
    "bypass.hint": {"uz": "Yoqilganda agent hech qanday tasdiqlash so'ramaydi — na kompyuterda, na botda: PowerShell, "
                          "Windows ilovalari, Chrome, fayllar, Telegram xabarlari, MCP serverlar hammasi darhol "
                          "bajariladi, «qilaveraymi?» deb so'ramaydi. Har bir avtomatik ruxsat Faoliyat jurnaliga "
                          "yoziladi. Bu — hamma chatlar uchun umumiy sozlama; har bir chat sarlavhasidagi ⚡ tugma bilan shu chat uchun alohida yoqish yoki o'chirish mumkin. Faqat kompyuterda yoqiladi; botdan /bypass all off bilan o'chirsa bo'ladi. «Never» "
                          "qoidalari va Lockdown baribir ishlaydi.",
                    "en": "When on, the agent asks for no confirmation — neither on the PC nor in the bot: PowerShell, "
                          "Windows apps, Chrome, files, Telegram messages and MCP servers all run at once, without "
                          "\"shall I go ahead?\". Every automatic approval is written to the Activity log. It is "
                          "the setting for every chat; the ⚡ button in a chat's header turns it on or off for that chat alone. "
                          "It is turned on only on the PC; /bypass all off in the bot turns it off. \"Never\" "
                          "rules and Lockdown "
                          "still apply.",
                    "ru": "Когда включено, агент не спрашивает подтверждений — ни на компьютере, ни в боте: "
                          "PowerShell, приложения Windows, Chrome, файлы, сообщения Telegram и MCP-серверы выполняются "
                          "сразу, без «продолжить?». Каждое автоматическое разрешение пишется в журнал. Это общая "
                          "настройка для всех чатов; кнопка ⚡ в заголовке чата включает или выключает её "
                          "только для этого чата. Включается только на компьютере; в боте /bypass all off выключает. Правила «Никогда» и Lockdown продолжают "
                          "действовать."},
    "bypass.turn_on": {"uz": "Yoqish", "en": "Turn on", "ru": "Включить"},
    "bypass.confirm": {"uz": "Bypass yoqilsa, agent hech narsani so'ramaydi: fayllarni o'chirish, dastur o'rnatish, "
                             "xabar yuborish, saytlarda harakat — hammasini o'zi bajaradi. Begona sayt yoki xabardagi "
                             "yashirin buyruq ham to'xtatilmaydi. Yoqasizmi?",
                       "en": "With bypass on, the agent asks about nothing: deleting files, installing programs, sending "
                             "messages, acting on websites — it does all of it itself. A hidden instruction in a "
                             "stranger's site or message isn't stopped either. Turn it on?",
                       "ru": "С bypass агент ни о чём не спрашивает: удаление файлов, установка программ, отправка "
                             "сообщений, действия на сайтах — всё делает сам. Скрытая команда на чужом сайте или в "
                             "сообщении тоже не будет остановлена. Включить?"},
    "bypass.badge": {"uz": "Bypass", "en": "Bypass", "ru": "Bypass"},
    "bypass.lockdown_off": {"uz": "Hozir Lockdown yoqilgan va u bypass'ni hamma joyda o'chirib turadi — bypass "
                                  "yoqilsa, Lockdown o'chadi.",
                            "en": "Lockdown is on right now and keeps bypass off everywhere — turning bypass on "
                                  "turns Lockdown off.",
                            "ru": "Сейчас включён Lockdown, и он держит bypass выключенным везде — если включить "
                                  "bypass, Lockdown выключится."},
    "bypass.lockdown_note": {"uz": "Lockdown yoqilgan, shuning uchun bypass ishlamayapti. Yuqoridagi Lockdown'ni "
                                   "o'chiring yoki shu yerda bypass'ni yoqing — Lockdown ham o'chadi.",
                             "en": "Lockdown is on, so bypass is off. Turn Lockdown off above, or turn bypass on "
                                   "here — that turns Lockdown off too.",
                             "ru": "Включён Lockdown, поэтому bypass не работает. Выключите Lockdown выше или "
                                   "включите bypass здесь — Lockdown тоже выключится."},
    "lockdown.title": {"uz": "Lockdown (qat'iy rejim)", "en": "Lockdown", "ru": "Lockdown (строгий режим)"},
    "lockdown.hint": {"uz": "Yoqilganda agentning interneti va avtomatik tasdiqlash o'chadi, bypass hech qaysi chatda "
                            "ishlamaydi, xavfli vositalar yopiladi. Dictator saqlangan xavfsizlik sozlamalarini "
                            "tekshira olmasa (masalan, eski versiya ishga tushganda), Lockdown o'zi yoqiladi — "
                            "o'chirish faqat shu yerda.",
                      "en": "When on, the agent's internet and auto-approve are off, bypass works in no chat and "
                            "risky tools are closed. If Dictator can't verify its saved security settings (for "
                            "example after an older version ran), Lockdown turns on by itself — it is turned off "
                            "only here.",
                      "ru": "Когда включён, интернет агента и автоподтверждение выключены, bypass не работает ни в "
                            "одном чате, опасные инструменты закрыты. Если Dictator не может проверить сохранённые "
                            "настройки безопасности (например, после запуска старой версии), Lockdown включается "
                            "сам — выключается он только здесь."},
    "lockdown.toggle": {"uz": "Lockdown rejimi", "en": "Lockdown mode", "ru": "Режим Lockdown"},
    "lockdown.off_confirm": {"uz": "Lockdown o'chirilsinmi? Internet va avtomatik tasdiqlash Lockdown'dan oldingi "
                                   "holatiga qaytadi, bypass yana ishlay oladi.",
                             "en": "Turn Lockdown off? Internet and auto-approve go back to how they were before "
                                   "Lockdown, and bypass can work again.",
                             "ru": "Выключить Lockdown? Интернет и автоподтверждение вернутся к состоянию до "
                                   "Lockdown, bypass снова сможет работать."},
    "lockdown.turn_off": {"uz": "O'chirish", "en": "Turn off", "ru": "Выключить"},
    "bypass.badge.tip": {"uz": "Agent ruxsat so'ramasdan ishlayapti (Agent kompyuteri sahifasida o'chiriladi)",
                         "en": "The agent works without asking (turn it off on the Agent computer page)",
                         "ru": "Агент работает без вопросов (выключается на странице «Компьютер агента»)"},
})

# work while the PC is locked
STRINGS.update({
    "win.acting.title": {"uz": "Agent ishlayotganda", "en": "While the agent works", "ru": "Пока агент работает"},
    "win.acting.hint": {"uz": "Agent kompyuterni boshqarayotganda Esc tugmasini ikki marta bossangiz, u darhol "
                              "to‘xtaydi: ochiq PowerShell skripti ham o‘chiriladi. Bu doim yoqiq.",
                        "en": "While the agent uses the PC, press Esc twice and it stops at once, a running "
                              "PowerShell script included. This is always on.",
                        "ru": "Пока агент управляет компьютером, дважды нажмите Esc, и он сразу остановится, "
                              "вместе с запущенным скриптом PowerShell. Это включено всегда."},
    "win.acting.pause": {"uz": "Sichqoncha yoki klaviaturaga tegsam, agent pauza qilsin (keyingi xabarimgacha)",
                         "en": "Pause the agent when I use the mouse or keyboard (until my next message)",
                         "ru": "Ставить агента на паузу, когда я трогаю мышь или клавиатуру (до моего "
                               "следующего сообщения)"},
    "win.acting.instant": {"uz": "Tezkor buyruqlar: «pastga», «keyingi tab», «notepadni och» modelsiz bajarilsin",
                           "en": "Instant commands: \u201cscroll down\u201d, \u201cnext tab\u201d, \u201copen "
                                 "Notepad\u201d run without the model",
                           "ru": "Быстрые команды: «вниз», «следующая вкладка», «открой блокнот» без модели"},
    "win.acting.instant_hint": {"uz": "Faqat butun xabar shunday buyruq bo‘lsa va faqat o‘zingiz yozganda (bu "
                                      "oyna yoki o‘z Telegram botingiz). Ruxsat qoidalari va so‘rovlar o‘z kuchida.",
                                "en": "Only when the whole message is such a command, and only from you (this "
                                      "window or your own Telegram bot). Your rules and approvals still apply.",
                                "ru": "Только когда всё сообщение — такая команда, и только от вас (это окно или "
                                      "ваш Telegram-бот). Правила и подтверждения действуют как обычно."},
    "win.locked.title": {"uz": "Kompyuter qulflanganda", "en": "While the PC is locked", "ru": "Когда компьютер заблокирован"},
    "win.locked.hint": {"uz": "Kompyuterni qulflab (Win+L) ketsangiz ham agent ishlayveradi: Chrome, PowerShell, "
                              "fayllar, Telegram, bot va rejalashtirilgan vazifalar. Buni haqiqiy qulf ostida "
                              "sinab ko'rganmiz. Faqat kompyuter uyquga ketmasligi kerak.",
                        "en": "Lock the PC (Win+L) and the agent keeps working: Chrome, PowerShell, files, Telegram, "
                              "the bot and scheduled tasks — tested under a real lock. The PC just mustn't go to sleep.",
                        "ru": "Заблокируйте компьютер (Win+L) — агент продолжит работать: Chrome, PowerShell, файлы, "
                              "Telegram, бот и задачи по расписанию (проверено на реальной блокировке). Главное — "
                              "чтобы компьютер не уснул."},
    "win.locked.enable": {"uz": "Qulflanganda ham ishlasin (uyquga ketmasin, Windows'ga kirganda o'zi ishga tushsin)",
                          "en": "Keep working while locked (no sleep, start with Windows)",
                          "ru": "Работать при блокировке (без сна, запуск вместе с Windows)"},
    "win.locked.awake": {"uz": "Dictator ishlayotganda kompyuter uyquga ketmaydi", "en": "The PC won't sleep while "
                         "Dictator runs", "ru": "Компьютер не уснёт, пока работает Dictator"},
    "win.locked.never_sleeps": {"uz": "Quvvat sozlamasida uyqu o'chiq", "en": "Sleep is off in the power settings",
                                "ru": "Сон отключён в настройках питания"},
    "win.locked.sleeps": {"uz": "Kompyuter {n} daqiqadan keyin uyquga ketadi — shu tugmani yoqing",
                          "en": "The PC sleeps after {n} min — turn this on", "ru": "Компьютер уснёт через {n} мин — "
                          "включите это"},
    "win.locked.may_sleep": {"uz": "Uyqu sozlamasini o'qib bo'lmadi — shu tugmani yoqing",
                             "en": "Couldn't read the sleep setting — turn this on",
                             "ru": "Не удалось прочитать настройку сна — включите это"},
    "win.locked.autostart": {"uz": "Windows'ga kirganingizda Dictator o'zi ishga tushadi",
                             "en": "Dictator starts when you sign in to Windows",
                             "ru": "Dictator запускается при входе в Windows"},
    "win.locked.no_autostart": {"uz": "Dictator Windows bilan birga ishga tushmaydi", "en": "Dictator doesn't start "
                                "with Windows", "ru": "Dictator не запускается вместе с Windows"},
    "win.locked.works": {"uz": "Qulf ostida ishlaydi: Chrome, PowerShell, fayllar, Telegram, bot, vazifalar, ilovalarda "
                               "bosish va qiymat yozish, oyna rasmi",
                         "en": "Works while locked: Chrome, PowerShell, files, Telegram, the bot, tasks, clicking and "
                               "filling apps, window screenshots",
                         "ru": "Работает при блокировке: Chrome, PowerShell, файлы, Telegram, бот, задачи, нажатия и "
                               "ввод в приложениях, снимки окон"},
    "win.locked.keyboard": {"uz": "Qulf paytida klaviatura bosish o'chiq (tugmalar parol maydoniga tushmasligi uchun); "
                                  "Microsoft Store ilovalari (Kalkulyator, Sozlamalar) uxlaydi",
                            "en": "Keyboard input is off while locked (so keys never reach the password box); "
                                  "Microsoft Store apps (Calculator, Settings) are suspended",
                            "ru": "Клавиатура при блокировке отключена (чтобы нажатия не попали в поле пароля); "
                                  "приложения Microsoft Store (Калькулятор, Параметры) приостановлены"},
    "win.locked.lid": {"uz": "Noutbuk qopqog'ini yopsangiz yoki quvvat tugmasini bossangiz, baribir uxlaydi",
                       "en": "Closing the lid or pressing the power button still puts it to sleep",
                       "ru": "Закрытие крышки или кнопка питания всё равно отправят его в сон"},
    "win.locked.reboot": {"uz": "Kompyuter qayta yuklansa (masalan, yangilanishdan keyin), Windows'ga parol bilan kirish "
                                "kerak — shundan keyin Dictator o'zi ishga tushadi",
                          "en": "After a restart (e.g. an update) someone has to sign in to Windows; Dictator then "
                                "starts by itself",
                          "ru": "После перезагрузки (например, обновления) нужно войти в Windows; затем Dictator "
                                "запустится сам"},
    "win.locked.lockdown": {"uz": "Lockdown yoqilgan, shuning uchun bypass ishlamayapti va qulf paytida "
                                  "tasdiqlash oynalarini hech kim bosa olmaydi: Agent kompyuteri → Lockdown'ni "
                                  "o'chiring",
                            "en": "Lockdown is on, so bypass is off and nobody can answer approval windows while "
                                  "locked: turn Lockdown off in Agent computer",
                            "ru": "Включён Lockdown, поэтому bypass не работает и во время блокировки никто не "
                                  "ответит на окна подтверждения: выключите Lockdown в «Компьютер агента»"},
    "win.locked.approvals": {"uz": "Qulf paytida kompyuterdagi tasdiqlash oynalarini bosib bo'lmaydi: Bypass "
                                   "permissions'ni yoki botda «Barcha tasdiqlashlarni telefondan berish»ni yoqing",
                             "en": "While locked, nobody can answer approval windows on the PC: turn on Bypass "
                                   "permissions or \"Answer every approval from the phone\" in the bot",
                             "ru": "При блокировке окна подтверждения на компьютере никто не нажмёт: включите Bypass "
                                   "permissions или «Отвечать на все запросы с телефона» в боте"},
})

# UI review fixes: translated dialog buttons, empty states, validation and file limits
STRINGS.update({
    "btn.confirm": {"uz": "Tasdiqlash", "en": "Confirm", "ru": "Подтвердить"},
    "btn.loosen": {"uz": "Baribir saqlash", "en": "Save anyway", "ru": "Всё равно сохранить"},
    "btn.close": {"uz": "Yopish", "en": "Close", "ru": "Закрыть"},
    "app.already_running": {"uz": "Dictator allaqachon ishlayapti (tray'ga qarang).",
                            "en": "Dictator is already running (look in the tray).",
                            "ru": "Dictator уже запущен (посмотрите в трее)."},
    "agent.reset_confirm": {"uz": "Agent to'xtatiladi va uning suhbatlari hamda o'rgangan narsalari o'chiriladi. "
                                  "O'rnatilgan agent, sozlamalar va maxfiy kalitlar qoladi.",
                            "en": "The agent stops and its conversations and learned state are deleted. The "
                                  "installed agent, settings and secrets stay.",
                            "ru": "Агент остановится, его разговоры и накопленное состояние будут удалены. "
                                  "Установленный агент, настройки и секреты останутся."},
    "secrets.bad_name": {"uz": "Nom faqat lotin harflari, raqamlar va _ dan iborat bo'lsin va raqam bilan "
                               "boshlanmasin (masalan GITHUB_TOKEN).",
                         "en": "Use only Latin letters, digits and _, not starting with a digit (e.g. GITHUB_TOKEN).",
                         "ru": "Только латинские буквы, цифры и _, не начиная с цифры (например GITHUB_TOKEN)."},
    "secrets.remove_confirm": {"uz": "«{name}» kaliti o'chirilsinmi? Agent uni boshqa ishlata olmaydi.",
                               "en": "Remove the secret “{name}”? The agent can no longer use it.",
                               "ru": "Удалить секрет «{name}»? Агент больше не сможет его использовать."},
    "secrets.empty": {"uz": "Hali kalit yo'q. «Qo'shish» bilan birinchisini kiriting — masalan GITHUB_TOKEN.",
                      "en": "No secrets yet. Use Add to enter the first one — for example GITHUB_TOKEN.",
                      "ru": "Секретов пока нет. Нажмите «Добавить», чтобы ввести первый — например GITHUB_TOKEN."},
    "mem.empty": {"uz": "Hali hech narsa eslab qolinmagan. Agent suhbatlardan o'zi eslab qoladi yoki «Qo'shish» "
                        "bilan o'zingiz kiriting.",
                  "en": "Nothing remembered yet. The agent learns from your chats, or use Add to enter a fact.",
                  "ru": "Пока ничего не запомнено. Агент учится из разговоров, или нажмите «Добавить»."},
    "mem.empty_filtered": {"uz": "Bu filtr bo'yicha hech narsa topilmadi.", "en": "Nothing matches this filter.",
                           "ru": "По этому фильтру ничего не найдено."},
    "chat.files_skipped": {"uz": "Bu fayllar qo'shilmadi (bir xabarga ko'pi bilan {n} ta fayl, jami {mb} MB): "
                                 "{names}",
                           "en": "These files weren't attached (at most {n} files, {mb} MB in total per message): "
                                 "{names}",
                           "ru": "Эти файлы не прикреплены (не больше {n} файлов и {mb} МБ на сообщение): {names}"},
    "lang.restart_now": {"uz": "Hozir qayta ochish", "en": "Restart now", "ru": "Перезапустить сейчас"},
    "lang.later": {"uz": "Keyinroq", "en": "Later", "ru": "Позже"},
})

# deep memory on this PC
STRINGS.update({
    "mem.deep.local": {"uz": "Chuqur xotirani shu kompyuterda ishga tushirish (Hindsight + PostgreSQL)",
                       "en": "Run deep memory on this PC (Hindsight + PostgreSQL)",
                       "ru": "Запускать глубокую память на этом компьютере (Hindsight + PostgreSQL)"},
    "mem.deep.restart": {"uz": "Qayta ishga tushirish", "en": "Restart", "ru": "Перезапустить"},
    "mem.deep.local.installing": {"uz": "Chuqur xotira o'rnatilmoqda… (birinchi marta bir necha daqiqa)",
                                  "en": "Installing deep memory… (a few minutes the first time)",
                                  "ru": "Устанавливается глубокая память… (в первый раз несколько минут)"},
    "mem.deep.local.starting": {"uz": "Chuqur xotira ishga tushmoqda… (birinchi marta modellar yuklanadi)",
                                "en": "Starting deep memory… (the first time downloads its models)",
                                "ru": "Запуск глубокой памяти… (в первый раз загружаются модели)"},
    "mem.deep.local.failed": {"uz": "Chuqur xotira ishga tushmadi.", "en": "Deep memory didn't start.",
                              "ru": "Глубокая память не запустилась."},
    "mem.deep.local.stopped": {"uz": "Chuqur xotira to'xtatilgan.", "en": "Deep memory is stopped.",
                               "ru": "Глубокая память остановлена."},
    "mem.deep.local.off": {"uz": "Chuqur xotira o'chiq. Yuqoridagi belgini yoqing.",
                           "en": "Deep memory is off. Turn on the switch above.",
                           "ru": "Глубокая память выключена. Включите переключатель выше."},
})

# Settings in one place, the setup guide, conversations from the bot and other apps
STRINGS.update({
    "page.settings": {"uz": "Sozlamalar", "en": "Settings", "ru": "Настройки"},
    "settings.group.agent": {"uz": "Agent", "en": "Agent", "ru": "Агент"},
    "settings.group.connections": {"uz": "Ulanishlar", "en": "Connections", "ru": "Подключения"},
    "settings.group.computer": {"uz": "Shu kompyuter", "en": "This PC", "ru": "Этот компьютер"},
    "settings.group.app": {"uz": "Ilova", "en": "App", "ru": "Приложение"},
    "settings.setup.title": {"uz": "Sozlashni yakunlang", "en": "Finish setting up", "ru": "Завершите настройку"},
    "settings.setup.progress": {"uz": "{total} ta qadamdan {done} tasi bajarildi", "en": "{done} of {total} steps done",
                                "ru": "Выполнено шагов: {done} из {total}"},
    "settings.setup.open": {"uz": "Sozlash yo'riqnomasi", "en": "Setup guide", "ru": "Мастер настройки"},
    "settings.setup.sub": {"uz": "Hammasini qadamma-qadam sozlash", "en": "Set everything up step by step",
                           "ru": "Пошаговая настройка всего"},
    "home.step.telegram": {"uz": "Telegram akkauntini ulang (ixtiyoriy)",
                           "en": "Connect your Telegram account (optional)",
                           "ru": "Подключите аккаунт Telegram (необязательно)"},
    "home.step.dictation": {"uz": "Diktovkani yoqing (ixtiyoriy)", "en": "Turn on dictation (optional)",
                            "ru": "Включите диктовку (необязательно)"},
    "guide.optional": {"uz": "ixtiyoriy", "en": "optional", "ru": "необязательно"},
    "guide.step": {"uz": "{n}-qadam, jami {total}", "en": "Step {n} of {total}", "ru": "Шаг {n} из {total}"},
    "guide.back": {"uz": "Orqaga", "en": "Back", "ru": "Назад"},
    "guide.skip": {"uz": "O'tkazib yuborish", "en": "Skip", "ru": "Пропустить"},
    "guide.next": {"uz": "Keyingi", "en": "Next", "ru": "Далее"},
    "guide.later": {"uz": "Keyinroq sozlayman", "en": "Set up later", "ru": "Настрою позже"},
    "guide.start": {"uz": "Boshlash", "en": "Get started", "ru": "Начать"},
    "guide.finish": {"uz": "Chatni ochish", "en": "Open the chat", "ru": "Открыть чат"},
    "guide.close": {"uz": "Yo'riqnomani yopish", "en": "Close the guide", "ru": "Закрыть мастер"},
    "guide.short.model": {"uz": "Model", "en": "Model", "ru": "Модель"},
    "guide.short.agent": {"uz": "Agent", "en": "Agent", "ru": "Агент"},
    "guide.short.telegram": {"uz": "Telegram", "en": "Telegram", "ru": "Telegram"},
    "guide.short.bot": {"uz": "Bot", "en": "Bot", "ru": "Бот"},
    "guide.short.dictation": {"uz": "Diktovka", "en": "Dictation", "ru": "Диктовка"},
    "guide.welcome.title": {"uz": "Dictator'ga xush kelibsiz", "en": "Welcome to Dictator",
                            "ru": "Добро пожаловать в Dictator"},
    "guide.welcome.text": {"uz": "Dictator — kompyuteringizda ishlaydigan AI agent. Uni quyidagi qadamlar bilan "
                                 "sozlaymiz. Ixtiyoriy qadamlarni o'tkazib yuborib, keyinroq Menyu → Sozlamalar'da "
                                 "qilishingiz mumkin.",
                           "en": "Dictator is an AI agent that works on your PC. Let's set it up in the steps below. "
                                 "You can skip the optional ones and do them later in Menu → Settings.",
                           "ru": "Dictator — ИИ-агент, который работает на вашем компьютере. Настроим его по шагам "
                                 "ниже. Необязательные шаги можно пропустить и сделать позже в Меню → Настройки."},
    "guide.welcome.language": {"uz": "Interfeys tili", "en": "Interface language", "ru": "Язык интерфейса"},
    "guide.what.model": {"uz": "Agent qaysi sun'iy intellekt bilan ishlaydi: provayder va API kalit "
                               "(yoki ChatGPT obunasi).",
                         "en": "Which AI the agent thinks with: a provider and its API key (or a ChatGPT plan).",
                         "ru": "Какой ИИ использует агент: провайдер и API-ключ (или подписка ChatGPT)."},
    "guide.what.agent": {"uz": "Agent ishlaydigan alohida muhit; Dictator uni o'zi tayyorlaydi.",
                         "en": "The separate place where the agent works; Dictator prepares it for you.",
                         "ru": "Отдельная среда, где работает агент; Dictator подготовит её сам."},
    "guide.what.telegram": {"uz": "Agent Telegram akkauntingizda xabarlarni o'qishi va yuborishi uchun.",
                            "en": "So the agent can read and send messages in your Telegram account.",
                            "ru": "Чтобы агент мог читать и отправлять сообщения в вашем Telegram."},
    "guide.what.bot": {"uz": "Telefoningizdan, istalgan joydan agentga vazifa berish uchun.",
                       "en": "To give the agent tasks from your phone, from anywhere.",
                       "ru": "Чтобы давать агенту задания с телефона, откуда угодно."},
    "guide.what.dictation": {"uz": "Istalgan dasturda gapirib yozish.", "en": "Type by voice in any app.",
                             "ru": "Голосовой ввод в любом приложении."},
    "guide.why.model": {"uz": "Provayderni tanlang, API kalitini kiriting va «Saqlash»ni bosing. ChatGPT obunangiz "
                              "bo'lsa, «ChatGPT obunasi»ni tanlab, kirish tugmasini bosing. Kalit shu kompyuterda "
                              "saqlanadi.",
                        "en": "Pick a provider, paste its API key and press Save. With a ChatGPT plan, choose "
                              "\u201cChatGPT plan\u201d and sign in instead. The key stays on this PC.",
                        "ru": "Выберите провайдера, вставьте API-ключ и нажмите «Сохранить». Если у вас подписка "
                              "ChatGPT, выберите её и войдите. Ключ хранится на этом компьютере."},
    "guide.why.agent": {"uz": "Agent ishlash rejimini tanlang. Model saqlangach agent o'zi ishga tushadi; birinchi "
                              "marta tayyorlanish bir necha daqiqa olishi mumkin. Holat «Tayyor» bo'lgach keyingi "
                              "qadamga o'ting.",
                        "en": "Choose how the agent runs. It starts by itself once the model is saved; the first "
                              "start can take a few minutes. Go on when the status says Ready.",
                        "ru": "Выберите режим работы агента. Он запустится сам после сохранения модели; первый "
                              "запуск может занять несколько минут. Продолжайте, когда статус станет «Готов»."},
    "guide.why.telegram": {"uz": "Telefon raqamingizni va Telegram yuborgan kodni kiriting. Shundan keyin agent "
                                 "sizning nomingizdan Telegram'da ishlay oladi; unga nimaga ruxsat berilishini shu "
                                 "sahifada belgilaysiz.",
                           "en": "Enter your phone number and the code Telegram sends. The agent can then work in "
                                 "Telegram on your behalf; you decide what it may do on this page.",
                           "ru": "Введите номер телефона и код от Telegram. После этого агент сможет работать в "
                                 "Telegram от вашего имени; что ему разрешено, вы решаете на этой странице."},
    "guide.why.bot": {"uz": "@BotFather'da bot yarating, tokenini shu yerga kiriting, botni yoqing va pastdagi kod "
                            "bilan uni o'zingizga bog'lang. Keyin agentga telefoningizdan yozasiz.",
                      "en": "Create a bot with @BotFather, paste its token here, turn the bot on and pair it with you "
                            "using the code below. Then you can message the agent from your phone.",
                      "ru": "Создайте бота в @BotFather, вставьте токен сюда, включите бота и привяжите его к себе "
                            "кодом ниже. После этого можно писать агенту с телефона."},
    "guide.why.dictation": {"uz": "Diktovkani yoqing va tezkor tugmani tanlang. Tugmani bosib gapiring — matn kursor "
                                  "turgan joyga yoziladi.",
                            "en": "Turn dictation on and choose a shortcut. Press it and speak — the text is typed "
                                  "where the cursor is.",
                            "ru": "Включите диктовку и выберите сочетание клавиш. Нажмите его и говорите — текст "
                                  "появится там, где курсор."},
    "guide.done.title": {"uz": "Hammasi tayyor", "en": "You're all set", "ru": "Всё готово"},
    "guide.done.almost": {"uz": "Deyarli tayyor", "en": "Almost there", "ru": "Почти готово"},
    "guide.done.text": {"uz": "Agentga birinchi vazifani chatda yozing. Sozlamalar doim Menyu → Sozlamalar'da.",
                        "en": "Write your first task to the agent in the chat. Settings are always in Menu → Settings.",
                        "ru": "Напишите агенту первое задание в чате. Настройки всегда в Меню → Настройки."},
    "guide.done.pending": {"uz": "Hali qilinmagan: {items}.", "en": "Not done yet: {items}.",
                           "ru": "Ещё не сделано: {items}."},
    "chat.src.bot": {"uz": "Telegram bot", "en": "Telegram bot", "ru": "Telegram-бот"},
    "chat.src.bot_note": {"uz": "Bu suhbat Telegram bot orqali bo'lgan. Shu yerdan davom ettirsangiz, agent avvalgi "
                                "gaplarni eslaydi; javob shu oynada chiqadi, Telegramga yuborilmaydi.",
                          "en": "This conversation happened through the Telegram bot. Continue it here and the agent "
                                "remembers what was said; replies show in this window, not in Telegram.",
                          "ru": "Этот разговор шёл через Telegram-бота. Продолжите его здесь — агент помнит "
                                "сказанное; ответы появятся в этом окне, а не в Telegram."},
    "chat.src.api_note": {"uz": "Bu suhbat boshqa ilova orqali bo'lgan. Shu yerdan davom ettirishingiz mumkin — agent "
                                "avvalgi gaplarni eslaydi.",
                          "en": "This conversation happened in another app. You can continue it here — the agent "
                                "remembers what was said.",
                          "ru": "Этот разговор шёл в другом приложении. Его можно продолжить здесь — агент помнит "
                                "сказанное."},
})

# Model page: model list, usage and limits, Claude Code.
STRINGS.update({
    "model.refresh": {"uz": "Ro'yxatni yangilash", "en": "Reload the list", "ru": "Обновить список"},
    "model.list.loading": {"uz": "Modellar ro'yxati olinmoqda…", "en": "Getting the model list…",
                           "ru": "Получаю список моделей…"},
    "model.list.live": {"uz": "Provayderda {n} ta model bor. Ro'yxatdan tanlang yoki nomini yozing.",
                        "en": "{n} models from the provider. Pick one or type a name.",
                        "ru": "У провайдера {n} моделей. Выберите из списка или впишите имя."},
    "model.list.builtin": {"uz": "Tavsiya etilgan modellar ko'rsatilmoqda ({error}).",
                           "en": "Showing the recommended models ({error}).",
                           "ru": "Показаны рекомендуемые модели ({error})."},
    "model.list.cached": {"uz": "Oldin olingan ro'yxat ko'rsatilmoqda ({error}).",
                          "en": "Showing the list fetched earlier ({error}).",
                          "ru": "Показан ранее полученный список ({error})."},
    "model.info.efforts": {"uz": "fikrlash: {levels}", "en": "reasoning: {levels}", "ru": "рассуждение: {levels}"},
    "model.info.default_effort": {"uz": "standart: {level}", "en": "default: {level}", "ru": "по умолчанию: {level}"},
    "model.info.context": {"uz": "kontekst {n}", "en": "context {n}", "ru": "контекст {n}"},
    "model.info.price": {"uz": "${inp} / ${out} 1M token uchun", "en": "${inp} / ${out} per 1M tokens",
                         "ru": "${inp} / ${out} за 1M токенов"},
    "model.info.alias": {"uz": "Claude Code taxallusi", "en": "Claude Code alias", "ru": "Псевдоним Claude Code"},
    "usage.section": {"uz": "Foydalanish va limitlar", "en": "Usage and limits", "ru": "Использование и лимиты"},
    "usage.refresh": {"uz": "Yangilash", "en": "Refresh", "ru": "Обновить"},
    "usage.loading": {"uz": "Ma'lumot olinmoqda…", "en": "Loading…", "ru": "Загрузка…"},
    "usage.window.5h": {"uz": "5 soatlik limit", "en": "5-hour limit", "ru": "Лимит на 5 часов"},
    "usage.window.day": {"uz": "Kunlik limit", "en": "Daily limit", "ru": "Дневной лимит"},
    "usage.window.week": {"uz": "Haftalik limit", "en": "Weekly limit", "ru": "Недельный лимит"},
    "usage.window.month": {"uz": "Oylik limit", "en": "Monthly limit", "ru": "Месячный лимит"},
    "usage.window.year": {"uz": "Yillik limit", "en": "Annual limit", "ru": "Годовой лимит"},
    "usage.window.usage": {"uz": "Foydalanish limiti", "en": "Usage limit", "ru": "Лимит использования"},
    "usage.window.usage2": {"uz": "Qo'shimcha limit", "en": "Secondary limit", "ru": "Дополнительный лимит"},
    "usage.window.spend": {"uz": "Xarajat limiti", "en": "Spend limit", "ru": "Лимит расходов"},
    "usage.window.credit": {"uz": "Kalit krediti", "en": "Key credit", "ru": "Кредит ключа"},
    "usage.window.rl:requests": {"uz": "So'rovlar", "en": "Requests", "ru": "Запросы"},
    "usage.window.rl:tokens": {"uz": "Tokenlar", "en": "Tokens", "ru": "Токены"},
    "usage.window.rl:input-tokens": {"uz": "Kirish tokenlari", "en": "Input tokens", "ru": "Входные токены"},
    "usage.window.rl:output-tokens": {"uz": "Chiqish tokenlari", "en": "Output tokens", "ru": "Выходные токены"},
    "usage.used": {"uz": "{used}% ishlatildi · {left}% qoldi", "en": "{used}% used · {left}% left",
                   "ru": "использовано {used}% · осталось {left}%"},
    "usage.count": {"uz": "{used} / {limit}", "en": "{used} / {limit}", "ru": "{used} / {limit}"},
    "usage.resets": {"uz": "{when} da yangilanadi", "en": "resets {when}", "ru": "сброс {when}"},
    "usage.plan": {"uz": "Tarif: {plan}", "en": "Plan: {plan}", "ru": "Тариф: {plan}"},
    "usage.credits": {"uz": "Kreditlar: {balance}", "en": "Credits: {balance}", "ru": "Кредиты: {balance}"},
    "usage.credits.unlimited": {"uz": "Kreditlar: cheksiz", "en": "Credits: unlimited", "ru": "Кредиты: без лимита"},
    "usage.credits.available": {"uz": "Kreditlar: bor", "en": "Credits: available", "ru": "Кредиты: есть"},
    "usage.reached": {"uz": "Limit tugagan — yangilanishini kuting yoki boshqa provayderga o'ting.",
                      "en": "The limit is reached — wait for the reset or switch provider.",
                      "ru": "Лимит исчерпан — дождитесь сброса или смените провайдера."},
    "usage.none": {"uz": "Bu provayder limitlarini Dictator orqali birinchi so'rovdan keyin ko'rsatadi.",
                   "en": "This provider shows its limits after the first request through Dictator.",
                   "ru": "Этот провайдер показывает лимиты после первого запроса через Dictator."},
    "usage.from_headers": {"uz": "Oxirgi javobdagi limitlar.", "en": "Limits from the last answer.",
                           "ru": "Лимиты из последнего ответа."},
    "usage.dictator": {"uz": "Dictator bugun: {n} so'rov", "en": "Dictator today: {n} requests",
                       "ru": "Dictator сегодня: {n} запросов"},
    "usage.updated": {"uz": "Yangilandi: {time}", "en": "Updated {time}", "ru": "Обновлено {time}"},
    "usage.error": {"uz": "Ma'lumot olinmadi: {error}", "en": "Couldn't get the data: {error}",
                    "ru": "Не удалось получить данные: {error}"},
    "usage.spent": {"uz": "Sarflangan: bugun ${day} · hafta ${week} · oy ${month}",
                    "en": "Spent: today ${day} · week ${week} · month ${month}",
                    "ru": "Потрачено: сегодня ${day} · неделя ${week} · месяц ${month}"},
    "cc.title": {"uz": "Claude Code (Claude obunasi)", "en": "Claude Code (Claude plan)",
                 "ru": "Claude Code (подписка Claude)"},
    "cc.notice": {"uz": "Anthropic Claude obunasidan (Claude Code'dagi login) boshqa ilovalarda foydalanishga "
                        "ruxsat bermaydi, shuning uchun Dictator agenti u orqali ishlamaydi. Bu yerda Claude "
                        "Code'ning o'z modelini tanlaysiz va obuna limitlarini kuzatasiz. Dictator agentiga Claude "
                        "kerak bo'lsa — Claude API kalitini ulang.",
                  "en": "Anthropic doesn't allow the Claude plan login (the one in Claude Code) in other apps, so "
                        "Dictator's agent doesn't run on it. Here you pick Claude Code's own model and watch the "
                        "plan's limits. For Claude in Dictator's agent, connect a Claude API key.",
                  "ru": "Anthropic не разрешает использовать вход по подписке Claude (тот, что в Claude Code) в "
                        "других приложениях, поэтому агент Dictator через неё не работает. Здесь вы выбираете "
                        "модель самого Claude Code и следите за лимитами подписки. Чтобы агент Dictator работал "
                        "на Claude, подключите API-ключ Claude."},
    "cc.use_api": {"uz": "Claude'ni API kalit bilan ulash", "en": "Use Claude with an API key",
                   "ru": "Подключить Claude по API-ключу"},
    "cc.save": {"uz": "Claude Code'ga saqlash", "en": "Save to Claude Code", "ru": "Сохранить в Claude Code"},
    "cc.saved": {"uz": "Claude Code yangi sessiyalarda {model} modelidan foydalanadi.",
                 "en": "Claude Code uses {model} in new sessions.",
                 "ru": "Claude Code будет использовать {model} в новых сессиях."},
    "cc.not_installed": {"uz": "Claude Code bu kompyuterda topilmadi. O'rnatish: {url}",
                         "en": "Claude Code isn't installed on this PC. Install it: {url}",
                         "ru": "Claude Code не найден на этом компьютере. Установка: {url}"},
    "cc.installed": {"uz": "Claude Code {version} · hozirgi model: {model}",
                     "en": "Claude Code {version} · current model: {model}",
                     "ru": "Claude Code {version} · текущая модель: {model}"},
    "cc.env": {"uz": "ANTHROPIC_MODEL muhit o'zgaruvchisi settings.json'dagi modeldan ustun turadi.",
               "en": "The ANTHROPIC_MODEL environment variable overrides the model in settings.json.",
               "ru": "Переменная окружения ANTHROPIC_MODEL главнее модели из settings.json."},
    "cc.connect": {"uz": "Limitlarni ulash", "en": "Connect limits", "ru": "Подключить лимиты"},
    "cc.connect_hint": {"uz": "5 soatlik va haftalik limitlarni Claude Code faqat o'z status line'iga beradi. "
                              "«Limitlarni ulash» Claude Code sozlamalariga kichik status line skriptini qo'shadi: "
                              "u limitlarni Dictator uchun saqlaydi. Istalgan payt uzish mumkin.",
                        "en": "Claude Code hands its 5-hour and weekly limits only to its status line. “Connect "
                              "limits” adds a small status line script to Claude Code's settings that saves them for "
                              "Dictator. You can disconnect it any time.",
                        "ru": "Лимиты на 5 часов и неделю Claude Code передаёт только своей строке состояния. "
                              "«Подключить лимиты» добавит в настройки Claude Code небольшой скрипт строки состояния, "
                              "который сохраняет их для Dictator. Отключить можно в любой момент."},
    "cc.other": {"uz": "Claude Code'da boshqa status line sozlangan: {command}. Almashtirsangiz, uzganda u qaytariladi.",
                 "en": "Claude Code already has a status line: {command}. If you replace it, disconnecting brings it "
                       "back.",
                 "ru": "В Claude Code уже есть строка состояния: {command}. Если заменить, при отключении она "
                       "вернётся."},
    "cc.replace": {"uz": "Almashtirish", "en": "Replace", "ru": "Заменить"},
    "cc.disconnect": {"uz": "Uzish", "en": "Disconnect", "ru": "Отключить"},
    "cc.waiting": {"uz": "Ulandi. Limitlar Claude Code'dagi keyingi javobdan keyin ko'rinadi (Pro, Max va Ultra "
                         "tariflarida).",
                   "en": "Connected. The limits show after Claude Code's next answer (Pro, Max and Ultra plans).",
                   "ru": "Подключено. Лимиты появятся после следующего ответа Claude Code (тарифы Pro, Max и "
                         "Ultra)."},
    "cc.limits_at": {"uz": "Limitlar Claude Code'dan: {time}", "en": "Limits from Claude Code at {time}",
                     "ru": "Лимиты от Claude Code: {time}"},
    "cc.tokens": {"uz": "Tokenlar (Claude Code loglaridan, taxminiy)", "en": "Tokens (from Claude Code's logs, approximate)",
                  "ru": "Токены (по журналам Claude Code, примерно)"},
    "cc.bucket.5h": {"uz": "Oxirgi 5 soat", "en": "Last 5 hours", "ru": "Последние 5 часов"},
    "cc.bucket.today": {"uz": "Bugun", "en": "Today", "ru": "Сегодня"},
    "cc.bucket.7d": {"uz": "7 kun", "en": "7 days", "ru": "7 дней"},
    "cc.col.model": {"uz": "Model", "en": "Model", "ru": "Модель"},
    "cc.col.requests": {"uz": "So'rov", "en": "Requests", "ru": "Запросы"},
    "cc.col.input": {"uz": "Kirish", "en": "Input", "ru": "Вход"},
    "cc.col.output": {"uz": "Chiqish", "en": "Output", "ru": "Выход"},
    "cc.col.cache": {"uz": "Kesh (o'qish)", "en": "Cache reads", "ru": "Чтение кэша"},
    "cc.col.cost": {"uz": "≈ API narxi", "en": "≈ API price", "ru": "≈ цена API"},
    "cc.cost_note": {"uz": "Narx API tariflari bo'yicha taxmin; obunada bu alohida to'lanmaydi.",
                     "en": "The price is an estimate at API rates; a plan doesn't bill it separately.",
                     "ru": "Цена — оценка по тарифам API; по подписке отдельно не списывается."},
    "cc.no_logs": {"uz": "Bu davrda Claude Code sessiyalari yo'q.", "en": "No Claude Code sessions in this period.",
                   "ru": "За этот период сессий Claude Code нет."},
    "cc.pick": {"uz": "Ro'yxatdan model tanlang.", "en": "Pick a model from the list.",
                "ru": "Выберите модель из списка."},
    "cc.failed": {"uz": "Claude Code sozlamasi o'zgarmadi: {error}", "en": "Claude Code's setting wasn't changed: {error}",
                  "ru": "Настройка Claude Code не изменена: {error}"},
})

# Updates (dictator.update, app/update_ui.py).
STRINGS.update({
    "update.button": {"uz": "Dictator {version} ga yangilash", "en": "Update Dictator to {version}",
                      "ru": "Обновить Dictator до {version}"},
    "update.title": {"uz": "Dictator yangilanishi", "en": "Dictator update", "ru": "Обновление Dictator"},
    "update.available": {"uz": "Yangi versiya chiqdi: {new} (sizda {current}).",
                         "en": "A new version is out: {new} (you have {current}).",
                         "ru": "Вышла новая версия: {new} (у вас {current})."},
    "update.notes": {"uz": "Nimalar yangi", "en": "What's new", "ru": "Что нового"},
    "update.release_page": {"uz": "Reliz sahifasi", "en": "Release page", "ru": "Страница релиза"},
    "update.keeps": {"uz": "Sozlamalar, kalitlar, chatlar, xotira va yuklab olingan modellar saqlanib qoladi — faqat "
                           "dastur fayllari yangilanadi. Dictator yopiladi va yangilangach o'zi qayta ochiladi.",
                     "en": "Settings, keys, chats, memory and downloaded models stay as they are — only the program "
                           "files are replaced. Dictator closes and opens again by itself when the update is done.",
                     "ru": "Настройки, ключи, чаты, память и скачанные модели сохраняются — заменяются только файлы "
                           "программы. Dictator закроется и сам откроется снова после обновления."},
    "update.now": {"uz": "Hozir yangilash", "en": "Update now", "ru": "Обновить сейчас"},
    "update.later": {"uz": "Keyinroq", "en": "Later", "ru": "Позже"},
    "update.skip": {"uz": "Bu versiyani o'tkazib yuborish", "en": "Skip this version", "ru": "Пропустить версию"},
    "update.downloading": {"uz": "Yuklab olinmoqda… {p}%", "en": "Downloading… {p}%", "ru": "Загрузка… {p}%"},
    "update.starting": {"uz": "O'rnatuvchi ishga tushmoqda. Windows ruxsat so'rasa, «Ha»ni bosing.",
                        "en": "Starting Setup. If Windows asks for permission, click “Yes”.",
                        "ru": "Запускается установщик. Если Windows попросит разрешение, нажмите «Да»."},
    "update.cancelled": {"uz": "Yangilash bekor qilindi: Windows ruxsati berilmadi.",
                         "en": "The update was cancelled: Windows permission wasn't given.",
                         "ru": "Обновление отменено: разрешение Windows не дано."},
    "update.failed": {"uz": "Yangilab bo'lmadi: {error}", "en": "Couldn't update: {error}",
                      "ru": "Не удалось обновить: {error}"},
    "update.not_installed": {"uz": "Bu nusxa o'rnatuvchi orqali o'rnatilmagan — yangi versiyani reliz sahifasidan "
                                   "yuklab oling.",
                             "en": "This copy wasn't installed by Setup — download the new version from the release "
                                   "page.",
                             "ru": "Эта копия установлена не установщиком — скачайте новую версию со страницы "
                                   "релиза."},
    "update.tray_title": {"uz": "Dictator {version} chiqdi", "en": "Dictator {version} is out",
                          "ru": "Вышел Dictator {version}"},
    "update.tray_text": {"uz": "Yangilash uchun bosing. Ma'lumotlaringiz saqlanib qoladi.",
                         "en": "Click to update. Your data stays as it is.",
                         "ru": "Нажмите, чтобы обновить. Ваши данные сохранятся."},
    "update.done_title": {"uz": "Dictator yangilandi", "en": "Dictator was updated", "ru": "Dictator обновлён"},
    "update.done_text": {"uz": "Endi {version} versiyasi ishlayapti.", "en": "Version {version} is running now.",
                         "ru": "Теперь работает версия {version}."},
    "update.failed_title": {"uz": "Yangilash tugamadi", "en": "The update didn't finish",
                            "ru": "Обновление не завершилось"},
    "update.failed_text": {"uz": "Dictator {version} o'rnatilmadi; avvalgi versiya ishlayapti. Jurnal: {log}",
                           "en": "Dictator {version} wasn't installed; the previous version is running. Log: {log}",
                           "ru": "Dictator {version} не установлен; работает прежняя версия. Журнал: {log}"},
    "update.section": {"uz": "Yangilanishlar", "en": "Updates", "ru": "Обновления"},
    "update.current": {"uz": "Versiya {version}", "en": "Version {version}", "ru": "Версия {version}"},
    "update.uptodate": {"uz": "bu eng so'nggi versiya.", "en": "this is the latest version.",
                        "ru": "это последняя версия."},
    "update.checking": {"uz": "Tekshirilmoqda…", "en": "Checking…", "ru": "Проверка…"},
    "update.check": {"uz": "Yangilanishlarni tekshirish", "en": "Check for updates", "ru": "Проверить обновления"},
    "update.auto": {"uz": "Yangilanishlarni avtomatik tekshirish", "en": "Check for updates automatically",
                    "ru": "Проверять обновления автоматически"},
    "update.checked": {"uz": "oxirgi tekshiruv: {time}", "en": "last checked {time}", "ru": "проверено {time}"},
    "update.check_failed": {"uz": "tekshirib bo'lmadi: {error}", "en": "couldn't check: {error}",
                            "ru": "не удалось проверить: {error}"},
    "update.skipped": {"uz": "bu versiya o'tkazib yuborilgan", "en": "this version is skipped",
                       "ru": "эта версия пропущена"},
})

# per-chat settings: model and bypass in the chat header
STRINGS.update({
    "chat.model.tip": {"uz": "Bu chat modeli", "en": "This chat's model", "ru": "Модель этого чата"},
    "chat.model.head": {"uz": "Bu chat qaysi modelda ishlasin", "en": "Model for this chat",
                        "ru": "Модель для этого чата"},
    "chat.model.default": {"uz": "Standart — {model}", "en": "Default — {model}", "ru": "По умолчанию — {model}"},
    "chat.model.default_word": {"uz": "standart", "en": "default", "ru": "по умолчанию"},
    "chat.model.loading": {"uz": "Modellar yuklanmoqda…", "en": "Loading models…", "ru": "Загрузка моделей…"},
    "chat.model.failed": {"uz": "Ro'yxatni olib bo'lmadi: {error}", "en": "Couldn't load the list: {error}",
                          "ru": "Не удалось загрузить список: {error}"},
    "chat.model.other": {"uz": "Boshqa model…", "en": "Another model…", "ru": "Другая модель…"},
    "chat.model.other.label": {"uz": "Model nomi (ro'yxatdan tanlang yoki yozing):",
                               "en": "Model id (pick from the list or type it):",
                               "ru": "Идентификатор модели (выберите или введите):"},
    "chat.model.refresh": {"uz": "Ro'yxatni yangilash", "en": "Refresh the list", "ru": "Обновить список"},
    "chat.model.note": {"uz": "Faqat shu chatga ta'sir qiladi. Provayder va kalit — Model sahifasida.",
                        "en": "Affects only this chat. Provider and key are on the Model page.",
                        "ru": "Влияет только на этот чат. Провайдер и ключ — на странице «Модель»."},
    "chat.bypass.tip.on": {"uz": "Bu chatda agent ruxsat so'ramasdan ishlaydi. Bosing — o'zgartirish",
                           "en": "In this chat the agent works without asking. Click to change",
                           "ru": "В этом чате агент работает без вопросов. Нажмите, чтобы изменить"},
    "chat.bypass.tip.off": {"uz": "Bypass: bu chatda agent tasdiqlash so'raydi. Bosing — o'zgartirish",
                            "en": "Bypass: in this chat the agent asks for confirmation. Click to change",
                            "ru": "Bypass: в этом чате агент спрашивает подтверждение. Нажмите, чтобы изменить"},
    "chat.bypass.head": {"uz": "Bypass — faqat shu chat uchun", "en": "Bypass — this chat only",
                         "ru": "Bypass — только для этого чата"},
    "chat.bypass.default": {"uz": "Umumiy sozlama bo'yicha (hozir {state})",
                            "en": "Follow the global setting (now {state})",
                            "ru": "Как в общей настройке (сейчас {state})"},
    "chat.bypass.on": {"uz": "Yoqilgan — hech narsani so'ramaydi", "en": "On — asks about nothing",
                       "ru": "Включён — ни о чём не спрашивает"},
    "chat.bypass.off": {"uz": "O'chiq — har doim tasdiqlash so'raydi", "en": "Off — always asks for confirmation",
                        "ru": "Выключен — всегда спрашивает подтверждение"},
    "chat.bypass.state.on": {"uz": "yoqilgan", "en": "on", "ru": "включён"},
    "chat.bypass.state.off": {"uz": "o'chiq", "en": "off", "ru": "выключен"},
    "chat.bypass.lockdown": {"uz": "Lockdown yoqilgan: bypass hamma chatlarda o'chiq",
                             "en": "Lockdown is on: bypass is off in every chat",
                             "ru": "Включён Lockdown: bypass выключен во всех чатах"},
    "chat.bypass.confirm": {"uz": "Shu chatda bypass yoqilsa, agent bu chatdan kelgan vazifalarda hech narsani "
                                  "so'ramaydi: fayllarni o'chirish, dastur o'rnatish, xabar yuborish, saytlarda harakat "
                                  "— hammasini o'zi bajaradi. Begona sayt yoki xabardagi yashirin buyruq ham "
                                  "to'xtatilmaydi. Boshqa chatlar o'z sozlamasida qoladi. Yoqasizmi?",
                            "en": "With bypass on in this chat, the agent asks about nothing for tasks from this chat: "
                                  "deleting files, installing programs, sending messages, acting on websites — it "
                                  "does all of it itself. A hidden instruction in a stranger's site or message isn't "
                                  "stopped either. Other chats keep their own setting. Turn it on?",
                            "ru": "С bypass в этом чате агент ни о чём не спрашивает в задачах из этого чата: "
                                  "удаление файлов, установка программ, отправка сообщений, действия на сайтах — всё "
                                  "делает сам. Скрытая команда на чужом сайте или в сообщении тоже не будет "
                                  "остановлена. Другие чаты сохраняют свою настройку. Включить?"},
})

# memory as linked notes, its graph and how it works; pinned chats
STRINGS.update({
    "mem.tab.notes": {"uz": "Eslatmalar", "en": "Notes", "ru": "Заметки"},
    "mem.tab.graph": {"uz": "Graf", "en": "Graph", "ru": "Граф"},
    "mem.tab.process": {"uz": "Qanday ishlaydi", "en": "How it works", "ru": "Как это работает"},
    "mem.filter.pages": {"uz": "Sahifalar ([[nomlar]])", "en": "Pages ([[names]])", "ru": "Страницы ([[имена]])"},
    "mem.filter.tags": {"uz": "Teglar", "en": "Tags", "ru": "Теги"},
    "mem.filter.deep": {"uz": "Chuqur xotira o'rgangani", "en": "Learned by deep memory",
                        "ru": "Выучено глубокой памятью"},
    "mem.back": {"uz": "Orqaga", "en": "Back", "ru": "Назад"},
    "mem.forward": {"uz": "Oldinga", "en": "Forward", "ru": "Вперёд"},
    "mem.note.pick": {"uz": "Chapdan eslatma yoki sahifani tanlang. [[Ism]] ko'rinishida yozilgan nomlar sahifaga "
                            "aylanadi: shu nomga tegishli hamma eslatmalar bir joyda bog'lanadi.",
                      "en": "Pick a note or a page on the left. Names written as [[Name]] become pages: every memory "
                            "about that name is linked in one place.",
                      "ru": "Выберите заметку или страницу слева. Имена, записанные как [[Имя]], становятся "
                            "страницами: все воспоминания об этом имени связаны в одном месте."},
    "mem.note.uses": {"uz": "{n} marta ishlatilgan", "en": "used {n} times", "ru": "использовано {n} раз"},
    "mem.note.pages": {"uz": "Sahifalar", "en": "Pages", "ru": "Страницы"},
    "mem.note.mentioned": {"uz": "tilga olingan", "en": "mentioned", "ru": "упомянуто"},
    "mem.note.related": {"uz": "O'xshash eslatmalar", "en": "Related notes", "ru": "Похожие заметки"},
    "mem.page.counts": {"uz": "{links} ta havola · {mentions} ta bog'lanmagan eslatma",
                        "en": "{links} links · {mentions} unlinked mentions",
                        "ru": "{links} ссылок · {mentions} несвязанных упоминаний"},
    "mem.page.deep_mentions": {"uz": "suhbatlarda {n} marta", "en": "{n} times in conversations",
                               "ru": "{n} раз в разговорах"},
    "mem.page.links": {"uz": "Havola qilgan eslatmalar ({n})", "en": "Linked from ({n})", "ru": "Ссылаются ({n})"},
    "mem.page.none": {"uz": "Hali hech bir eslatma havola qilmagan.", "en": "No note links it yet.",
                      "ru": "Пока ни одна заметка не ссылается."},
    "mem.page.mentions": {"uz": "Bog'lanmagan eslatmalar ({n})", "en": "Unlinked mentions ({n})",
                          "ru": "Несвязанные упоминания ({n})"},
    "mem.page.link_it": {"uz": "Bog'lash", "en": "Link", "ru": "Связать"},
    "mem.page.with": {"uz": "Birga uchraydi", "en": "Comes up with", "ru": "Встречается вместе с"},
    "mem.page.learned": {"uz": "Chuqur xotira o'rgangani", "en": "What deep memory learned",
                         "ru": "Что выучила глубокая память"},
    "mem.link.done": {"uz": "Bog'landi.", "en": "Linked.", "ru": "Связано."},
    "mem.edit.link_hint": {"uz": "Odam, joy yoki loyiha nomini [[Ism]] qilib yozing — eslatmalar shu nom orqali "
                                 "bog'lanadi. [[ yozsangiz, mavjud sahifalar chiqadi. #teg — guruhlash uchun.",
                           "en": "Write a person, place or project as [[Name]] and memories connect through it. "
                                 "Typing [[ lists the existing pages. #tag groups notes.",
                           "ru": "Пишите человека, место или проект как [[Имя]] — воспоминания свяжутся через "
                                 "него. При вводе [[ появится список страниц. #тег — для группировки."},
    "mem.graph.search": {"uz": "Grafda qidirish…", "en": "Search the graph…", "ru": "Поиск по графу…"},
    "mem.graph.tags": {"uz": "Teglar", "en": "Tags", "ru": "Теги"},
    "mem.graph.related": {"uz": "O'xshashlar", "en": "Related", "ru": "Похожие"},
    "mem.graph.deep": {"uz": "Chuqur xotira", "en": "Deep memory", "ru": "Глубокая память"},
    "mem.graph.orphans": {"uz": "Yolg'iz eslatmalar", "en": "Lone notes", "ru": "Одиночные заметки"},
    "mem.graph.fit": {"uz": "Moslash", "en": "Fit", "ru": "Вписать"},
    "mem.graph.window": {"uz": "Alohida oynada", "en": "Open in a window", "ru": "В отдельном окне"},
    "mem.graph.empty": {"uz": "Graf hozircha bo'sh. Eslatma qo'shing yoki agent bilan suhbatlashing — [[Ism]] "
                              "bilan yozilgan nomlar bu yerda bog'lanadi.",
                        "en": "The graph is empty for now. Add a note or talk to the agent — names written as "
                              "[[Name]] connect here.",
                        "ru": "Граф пока пуст. Добавьте заметку или поговорите с агентом — имена, записанные как "
                              "[[Имя]], свяжутся здесь."},
    "mem.graph.hint": {"uz": "g'ildirak — kattalashtirish, sudrash — siljitish, ikki marta bosish — ochish",
                       "en": "wheel zooms, drag moves, double-click opens",
                       "ru": "колесо — масштаб, перетаскивание — сдвиг, двойной щелчок — открыть"},
    "mem.graph.stats": {"uz": "{notes} eslatma · {pages} sahifa · {links} bog'lanish",
                        "en": "{notes} notes · {pages} pages · {links} links",
                        "ru": "{notes} заметок · {pages} страниц · {links} связей"},
    "mem.graph.degree": {"uz": "{n} ta bog'lanish", "en": "{n} connections", "ru": "{n} связей"},
    "mem.graph.open": {"uz": "Ochish", "en": "Open", "ru": "Открыть"},
    "mem.legend.page": {"uz": "Sahifa", "en": "Page", "ru": "Страница"},
    "mem.legend.note": {"uz": "Eslatma", "en": "Note", "ru": "Заметка"},
    "mem.legend.tag": {"uz": "Teg", "en": "Tag", "ru": "Тег"},
    "mem.flow.explain": {"uz": "Har bir xabarda Dictator xotiradan mos eslatmalarni topib agentga qo'shadi, ular bilan "
                               "[[havola]] orqali bog'langanlarini ham. Suhbatlar chuqur xotiraga yuboriladi: u odamlar, "
                               "joylar va voqealarni o'zi ajratib, bog'laydi. Har kuni agent xotirani ko'rib chiqib "
                               "yangilaydi. Quyida bularning hammasi jonli ko'rinadi.",
                         "en": "With every message Dictator finds the memories that fit and adds them for the agent, "
                               "along with the ones [[linked]] to them. Conversations go to deep memory, which picks "
                               "out people, places and events and connects them on its own. Every day the agent "
                               "reviews the memory. All of it shows live below.",
                         "ru": "С каждым сообщением Dictator находит подходящие воспоминания и добавляет их агенту — "
                               "вместе со [[связанными]] с ними. Разговоры уходят в глубокую память: она сама выделяет "
                               "людей, места и события и связывает их. Каждый день агент пересматривает память. Всё "
                               "это видно ниже вживую."},
    "mem.flow.chats": {"uz": "Suhbatlar", "en": "Conversations", "ru": "Разговоры"},
    "mem.flow.chats.detail": {"uz": "saqlangan xabar va javoblar", "en": "messages and replies kept",
                              "ru": "сохранённых сообщений и ответов"},
    "mem.flow.notes": {"uz": "Eslatmalar", "en": "Notes", "ru": "Заметки"},
    "mem.flow.notes.detail": {"uz": "{pages} sahifa · {links} bog'lanish", "en": "{pages} pages · {links} links",
                              "ru": "{pages} страниц · {links} связей"},
    "mem.flow.index": {"uz": "Ma'no indeksi", "en": "Meaning index", "ru": "Смысловой индекс"},
    "mem.flow.index.on": {"uz": "vektor · {model}", "en": "vectors · {model}", "ru": "векторов · {model}"},
    "mem.flow.index.off": {"uz": "o'chiq — so'zlar bo'yicha qidiradi", "en": "off — searches by words",
                           "ru": "выключен — поиск по словам"},
    "mem.flow.deep": {"uz": "Chuqur xotira", "en": "Deep memory", "ru": "Глубокая память"},
    "mem.flow.deep.on": {"uz": "{facts} fakt · {observations} kuzatuv · navbatda {pending}",
                         "en": "{facts} facts · {observations} observations · {pending} queued",
                         "ru": "{facts} фактов · {observations} наблюдений · в очереди {pending}"},
    "mem.flow.deep.off": {"uz": "ishlamayapti", "en": "not running", "ru": "не работает"},
    "mem.flow.recall": {"uz": "Chatga eslash", "en": "Recall into chats", "ru": "Вспоминание в чатах"},
    "mem.flow.recall.detail": {"uz": "{hits} tasida topdi · o'rtacha {ms} ms", "en": "found something {hits} times · "
                               "{ms} ms on average", "ru": "нашла что-то {hits} раз · в среднем {ms} мс"},
    "mem.activity": {"uz": "Jonli jarayon", "en": "Live activity", "ru": "Активность"},
    "mem.activity.empty": {"uz": "Hali hech narsa bo'lmadi. Chatda yozing — xotira nimani eslaganini shu yerda "
                                 "ko'rasiz.",
                           "en": "Nothing yet. Write in a chat — what memory recalls shows up here.",
                           "ru": "Пока ничего. Напишите в чате — здесь будет видно, что вспомнила память."},
    "mem.act.recall": {"uz": "Eslandi: {n} ta eslatma qo'shildi · {ms} ms", "en": "Recalled: {n} added · {ms} ms",
                       "ru": "Вспомнила: добавлено {n} · {ms} мс"},
    "mem.act.recall_none": {"uz": "Eslash: mos eslatma yo'q · {ms} ms", "en": "Recall: nothing fit · {ms} ms",
                            "ru": "Вспоминание: ничего не подошло · {ms} мс"},
    "mem.act.save": {"uz": "Saqlandi", "en": "Saved", "ru": "Сохранено"},
    "mem.act.forget": {"uz": "Unutildi", "en": "Forgotten", "ru": "Забыто"},
    "mem.act.sync": {"uz": "Chuqur xotiraga yuborildi", "en": "Sent to deep memory", "ru": "Отправлено в глубокую "
                     "память"},
    "mem.act.sync_turns": {"uz": "Chuqur xotiraga {n} ta xabar-javob yuborildi", "en": "Sent {n} conversation "
                           "turns to deep memory", "ru": "В глубокую память отправлено {n} реплик"},
    "mem.act.review": {"uz": "Ko'rib chiqish", "en": "Review", "ru": "Пересмотр"},
    "mem.act.deep": {"uz": "Chuqur xotira", "en": "Deep memory", "ru": "Глубокая память"},
    "mem.act.index": {"uz": "Ma'no indeksi", "en": "Meaning index", "ru": "Смысловой индекс"},
    "mem.act.info": {"uz": "Xotira", "en": "Memory", "ru": "Память"},
    "chat.pin": {"uz": "Tepaga qadash", "en": "Pin to top", "ru": "Закрепить"},
    "chat.unpin": {"uz": "Qadashni olish", "en": "Unpin", "ru": "Открепить"},
})

# skill packs (Settings → Skills, dictator.packs)
STRINGS.update({
    "page.skills": {"uz": "Skillar", "en": "Skills", "ru": "Навыки"},
    "sub.skills": {"uz": "{n} ta yoqilgan", "en": "{n} on", "ru": "Включено: {n}"},
    "sub.skills.none": {"uz": "ECC va boshqa skill paketlari", "en": "ECC and other skill packs",
                        "ru": "ECC и другие пакеты навыков"},
    "skills.hint": {
        "uz": "Skill paketlari agentga tayyor ish usullarini beradi: rejalashtirish, TDD, kod tekshiruvi, xavfsizlik, "
              "tadqiqot, yozish. Yoqilgan har bir narsa har so'rovga ~25 token qo'shadi; matni faqat kerak bo'lganda "
              "o'qiladi. Har bir narsa yoqilishidan oldin xavfli ko'rsatmalarga tekshiriladi.",
        "en": "Skill packs give the agent ready ways of working: planning, TDD, code review, security, research, "
              "writing. Each item that is on adds ~25 tokens to every request; its text is read only when needed. "
              "Everything is scanned for risky instructions before it can be turned on.",
        "ru": "Пакеты навыков дают агенту готовые способы работы: планирование, TDD, ревью кода, безопасность, "
              "исследования, тексты. Каждый включённый элемент добавляет ~25 токенов к каждому запросу; текст "
              "читается только при необходимости. Всё проверяется на опасные инструкции до включения."},
    "skills.summary": {"uz": "Yoqilgan: {on}/{limit} · har so'rovga ~{tokens} token",
                       "en": "On: {on}/{limit} · ~{tokens} tokens in every request",
                       "ru": "Включено: {on}/{limit} · ~{tokens} токенов в каждом запросе"},
    "skills.too_many": {"uz": "Ko'p narsa yoqilgan: ishlatmaydiganlaringizni o'chiring.",
                        "en": "Many items are on: turn off what you don't use.",
                        "ru": "Включено много: выключите то, чем не пользуетесь."},
    "skills.docker": {"uz": "Paketlar agentga native (standart) rejimda qo'llanadi.",
                      "en": "Packs reach the agent in the native (default) mode.",
                      "ru": "Пакеты применяются к агенту в нативном (стандартном) режиме."},
    "skills.packs": {"uz": "Paketlar", "en": "Packs", "ru": "Пакеты"},
    "skills.items": {"uz": "Tarkibi", "en": "Contents", "ru": "Содержимое"},
    "skills.audit": {"uz": "Xavfsizlik tekshiruvi", "en": "Security check", "ru": "Проверка безопасности"},
    "skills.audit.hint": {
        "uz": "Agentning skillari (o'zi saqlaganlari ham), hook'lar, plaginlar, MCP serverlar va ruxsat "
              "sozlamalarini xavfli ko'rsatmalarga tekshiradi. Hech narsani o'zgartirmaydi.",
        "en": "Checks the agent's skills (its own too), hooks, plugins, MCP servers and permission switches for risky "
              "instructions. Changes nothing.",
        "ru": "Проверяет навыки агента (и сохранённые им самим), хуки, плагины, MCP-серверы и переключатели "
              "разрешений на опасные инструкции. Ничего не меняет."},
    "skills.audit.run": {"uz": "Tekshirish", "en": "Check", "ru": "Проверить"},
    "skills.download": {"uz": "Yuklab olish", "en": "Download", "ru": "Скачать"},
    "skills.downloading": {"uz": "Yuklanmoqda…", "en": "Downloading…", "ru": "Скачивание…"},
    "skills.update": {"uz": "Yangilash", "en": "Update", "ru": "Обновить"},
    "skills.remove": {"uz": "Paketni o'chirish", "en": "Remove pack", "ru": "Удалить пакет"},
    "skills.remove.ask": {"uz": "{pack} paketi va undan yoqilgan narsalar o'chirilsinmi?",
                          "en": "Remove the pack {pack} and turn its items off?",
                          "ru": "Удалить пакет {pack} и выключить его элементы?"},
    "skills.add.placeholder": {"uz": "https://github.com/egasi/repo", "en": "https://github.com/owner/repo",
                               "ru": "https://github.com/владелец/repo"},
    "skills.add.suggested": {"uz": "Taklif qilinadi: {names}", "en": "Suggested: {names}",
                             "ru": "Рекомендуем: {names}"},
    "skills.pack.state": {"uz": "{on} ta yoqilgan · {total} ta narsa · commit {commit}",
                          "en": "{on} on · {total} items · commit {commit}",
                          "ru": "включено {on} · элементов {total} · коммит {commit}"},
    "skills.pack.not_downloaded": {"uz": "Hali yuklanmagan", "en": "Not downloaded yet", "ru": "Ещё не скачан"},
    "skills.search": {"uz": "Qidirish…", "en": "Search…", "ru": "Поиск…"},
    "skills.kind.all": {"uz": "Hammasi", "en": "All kinds", "ru": "Все типы"},
    "skills.group.all": {"uz": "Barcha guruhlar", "en": "All groups", "ru": "Все группы"},
    "skills.only_on": {"uz": "Faqat yoqilganlar", "en": "Only what is on", "ru": "Только включённые"},
    "skills.apply": {"uz": "Saqlash", "en": "Save", "ru": "Сохранить"},
    "skills.view": {"uz": "Matnini ko'rish", "en": "View text", "ru": "Показать текст"},
    "skills.shown": {"uz": "{shown} ta ko'rsatildi ({total} tadan)", "en": "Showing {shown} of {total}",
                     "ru": "Показано {shown} из {total}"},
    "skills.confirm.risky": {"uz": "Bu narsalar tekshiruvda ogohlantirish oldi yoki kod ishga tushiradi. "
                                   "Baribir yoqilsinmi?\n\n{text}",
                             "en": "These items got warnings in the scan or run code. Turn them on anyway?\n\n{text}",
                             "ru": "Эти элементы получили предупреждения при проверке или запускают код. "
                                   "Всё равно включить?\n\n{text}"},
    "skills.confirm.on": {"uz": "Yoqish", "en": "Turn on", "ru": "Включить"},
    "skills.saved": {"uz": "Saqlandi: {on} ta yoqildi, {off} ta o'chirildi.", "en": "Saved: {on} on, {off} off.",
                     "ru": "Сохранено: включено {on}, выключено {off}."},
    "skills.refused": {"uz": "Yoqilmadi: {items}", "en": "Not turned on: {items}", "ru": "Не включено: {items}"},
    "skills.conflicts": {"uz": "Nomi band, o'tkazib yuborildi: {items}", "en": "Name taken, skipped: {items}",
                         "ru": "Имя занято, пропущено: {items}"},
    "skills.verdict.risky": {"uz": "xavfli bo'lishi mumkin", "en": "may be risky", "ru": "может быть опасно"},
    "skills.verdict.caution": {"uz": "e'tibor bering", "en": "look before use", "ru": "проверьте"},
    "skills.verdict.blocked": {"uz": "bloklangan", "en": "blocked", "ru": "заблокировано"},
    "skills.kind.skill": {"uz": "skill", "en": "skill", "ru": "навык"},
    "skills.kind.command": {"uz": "buyruq", "en": "command", "ru": "команда"},
    "skills.kind.agent": {"uz": "rol", "en": "role", "ru": "роль"},
    "skills.kind.rule": {"uz": "qoidalar", "en": "rules", "ru": "правила"},
    "skills.kind.context": {"uz": "rejim", "en": "mode", "ru": "режим"},
    "skills.kind.mcp": {"uz": "MCP", "en": "MCP", "ru": "MCP"},
    "skills.kind.hook": {"uz": "hook", "en": "hook", "ru": "хук"},
})

STRINGS.update({
    "native.title": {"uz": "Tezkor dvigatel", "en": "Native engine", "ru": "Быстрый движок"},
    "native.hint": {
        "uz": "Qisqartma, mikrofon, joylashtirish va oynalarni boshqarish tez ishlashi uchun Dictator alohida "
              "tezkor yordamchi dastur (dictator-native.exe) ishlatadi. U buzilsa, odatdagi usulga o'tiladi.",
        "en": "For fast shortcuts, microphone, pasting and window control Dictator can use a separate fast helper "
              "program (dictator-native.exe). If it breaks, the usual way takes over.",
        "ru": "Для быстрых горячих клавиш, микрофона, вставки и управления окнами Dictator может использовать "
              "отдельную быструю программу-помощник (dictator-native.exe). Если она сломается, включится обычный "
              "способ."},
    "native.enabled": {"uz": "Tezkor dvigatelni yoqish", "en": "Use the native engine",
                       "ru": "Использовать быстрый движок"},
    "native.retry": {"uz": "Qayta urinish", "en": "Retry", "ru": "Повторить"},
    "native.error": {"uz": "Oxirgi xato", "en": "Last error", "ru": "Последняя ошибка"},
    "native.advanced": {"uz": "Qo'shimcha", "en": "Advanced", "ru": "Дополнительно"},
    "native.advanced.hint": {
        "uz": "Avtomatik: tezkor dvigatel tayyor bo'lsa ishlatiladi. Yoqilgan: har doim. O'chirilgan: odatdagi usul.",
        "en": "Automatic: used when the helper is ready. On: always when it can run. Off: the usual way.",
        "ru": "Автоматически: используется, когда помощник готов. Вкл: всегда, когда он может работать. "
              "Выкл: обычный способ."},
    "native.state.disabled": {"uz": "O'chirilgan", "en": "Off", "ru": "Выключен"},
    "native.state.off": {"uz": "To'xtatilgan", "en": "Stopped", "ru": "Остановлен"},
    "native.state.starting": {"uz": "Ishga tushmoqda…", "en": "Starting…", "ru": "Запускается…"},
    "native.state.ready": {"uz": "Tayyor", "en": "Ready", "ru": "Готов"},
    "native.state.restarting": {"uz": "Qayta ishga tushmoqda…", "en": "Restarting…", "ru": "Перезапускается…"},
    "native.state.failed": {"uz": "Ishlamadi — odatdagi usul ishlatilmoqda",
                            "en": "Failed — the usual way is used",
                            "ru": "Сбой — используется обычный способ"},
    "native.mode.auto": {"uz": "Avtomatik", "en": "Automatic", "ru": "Автоматически"},
    "native.mode.on": {"uz": "Yoqilgan", "en": "On", "ru": "Вкл"},
    "native.mode.off": {"uz": "O'chirilgan", "en": "Off", "ru": "Выкл"},
    "native.cap.hook": {"uz": "Qisqartma tutqichi (klaviatura)", "en": "Shortcut hook (keyboard)",
                        "ru": "Перехват горячих клавиш"},
    "native.cap.audio": {"uz": "Mikrofon", "en": "Microphone", "ru": "Микрофон"},
    "native.cap.whisper": {"uz": "Nutqni matnga aylantirish", "en": "Speech recognition",
                           "ru": "Распознавание речи"},
    "native.cap.paste": {"uz": "Matnni joylashtirish", "en": "Pasting text", "ru": "Вставка текста"},
    "native.cap.input": {"uz": "Klaviatura va sichqoncha yuborish", "en": "Sending keys and mouse",
                         "ru": "Отправка клавиш и мыши"},
    "native.cap.uia": {"uz": "Oynalarni ko'rish va boshqarish", "en": "Reading and driving windows",
                       "ru": "Чтение и управление окнами"},
})

_lang = "uz"


def system_language() -> str:
    try:
        code = (locale.getlocale()[0] or "").lower()
    except ValueError:
        code = ""
    if code.startswith(("ru", "russian")):
        return "ru"
    if code.startswith(("en", "english")):
        return "en"
    return "uz"


def set_language(lang: str) -> None:
    global _lang
    _lang = lang if lang in ("uz", "en", "ru") else system_language()


def language() -> str:
    return _lang


def tr(key: str, **fmt: object) -> str:
    entry = STRINGS.get(key)
    text = (entry.get(_lang) or entry.get("en") or key) if entry else key
    return text.format(**fmt) if fmt else text
