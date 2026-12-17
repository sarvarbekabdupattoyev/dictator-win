**[O'zbekcha](#ozbekcha) · [English](#english) · [Русский](#русский)**

**Sayt · Website · Сайт: [diktator.uz](https://diktator.uz)**

**Privacy:** [PRIVACY.md](https://github.com/sarvarbekabdupattoyev/dictator-win/blob/main/PRIVACY.md)

## O'zbekcha

### 0.8.0 da nimalar yangi

- **Esc'ni ikki marta bosing — agent to'xtaydi.** Agent kompyuterni boshqarayotganda Esc'ni bir soniya ichida ikki
  marta bossangiz, uning kompyuterdagi ishi darhol to'xtaydi, ishlab turgan PowerShell skripti ham o'chiriladi.
  Agentning o'zi bosgan tugmalar hisobga olinmaydi. Bu doim yoqiq.
- **Sichqoncha yoki klaviaturaga tegsangiz, agent pauza qiladi.** U yozishni ham yarmida to'xtatadi, nima qilganini
  va nima qolganini aytadi va sizni kutadi; keyingi xabaringiz bilan yana ishlaydi. Dictator oynalaridagi (chat,
  tasdiqlash) bosishlaringiz hisobga olinmaydi; agent faqat fonda PowerShell skriptini ishlatayotgan bo'lsa, siz
  ishlashda davom etaverasiz. **Sozlamalar → Windows → Agent ishlayotganda** da o'chirish mumkin.
- **Skrinshotlarda parollar ko'rinmaydi.** Rasm modelga borishidan oldin oynadagi parol maydonlari (UI Automation
  `IsPassword`) qora rang bilan yopiladi. Maydonlarni aniqlab bo'lmasa yoki ularni rasmda aniq joylab bo'lmasa
  (Windows masshtablagan eski ilova), rasm umuman olinmaydi.
- **Modelsiz tezkor buyruqlar.** «pastga aylantir», «keyingi tab», «sahifani yangila», «oynani yig'», «notepadni och», «press ctrl+s»
  kabi xabar millisekundlarda bajariladi, modelga so'rov ketmaydi. O'zbek, ingliz va rus tillarida; faqat butun
  xabar shunday buyruq bo'lsa va faqat o'zingiz yozsangiz (Dictator oynasi yoki o'z Telegram botingiz, ovozli
  xabar ham). Agent savoliga javob («oldinga», «yangila», «pastga») buyruq hisoblanmaydi — u modelga boradi. Buyruq Dictator
  orqasidagi oynaga boradi. **Ruxsat / So'rash / Hech qachon** qoidalari va tasdiqlash avvalgidek ishlaydi; Lockdown
  yoqilganda buyruqlar ishlamaydi. Shu bo'limda o'chiriladi.

0.7.0 alohida chiqmadi: uning yangiliklari ham shu relizda.

### 0.7.0 da nimalar yangi

- **Windows ilovalarida ishlash tezlashdi.** Agent vaqtining deyarli hammasi harakatlarga emas, modelga
  borib-kelishga ketar edi. O'lchovimizda bitta Bloknot oynasini kichraytirish, kattalashtirish va ko'chirish
  uchun modelga 25 ta so'rov va ~70 soniya ketdi; harakatlarning o'zi bir soniyadan kam edi. Endi:
  - **Qidiruvsiz.** Agent Windows vositalarini boshidanoq biladi va to'g'ridan-to'g'ri chaqiradi — har xabarda
    2–3 so'rov kam.
  - **Bitta chaqiruvda ko'p qadam.** 12 tagacha amal ketma-ket bajariladi va birinchi xatoda to'xtaydi.
  - **Tugma nomi bo'yicha.** «Saqlash» tugmasini nomi bilan bosadi; buning uchun avval butun oynani o'qimaydi.
    Ikki element mos kelsa, taxmin qilmaydi.
  - **Javobda yangi holat.** Har bir amal oynaning holatini, ochilgan dialogni va element holatini qaytaradi —
    qayta tekshirish kerak emas.
  - **Aniq kutish.** Oyna tinchishi bilan davom etadi, qat'iy pauza yo'q.

  Shu vazifa endi 3–4 so'rovga sig'ishi kerak (necha soniya tejalishi modelingiz tezligiga bog'liq). Har bir qadam
  avvalgidek sizning **Ruxsat / So'rash / Hech qachon** qoidangizdan va tasdiqlashdan o'tadi.
- **Tezkor dvigatel** (`dictator-native.exe`) — Rust'da yozilgan kichik alohida dastur: diktovka qisqartmasi,
  mikrofon, matn joylashtirish, klaviatura va sichqoncha, UI Automation va Whisper. O'lchangan: tugma bosilishiga
  javob 2–7 mikrosoniya (ilova band bo'lgani qisqartmaga ta'sir qilmaydi), katta oynani o'qish ~1,5 baravar tez
  (73 → 48 ms). **Dastlab o'chiq**: **Sozlamalar → Diktovka → Tezkor dvigatel** da yoqiladi; holati va «Qayta
  urinish» tugmasi shu yerda, «Qo'shimcha» bo'limida har bir qism alohida sozlanadi. U ishlamasa yoki o'chirilsa,
  Dictator avvalgi usulda ishlayveradi. Whisper «Avtomatik» holatda avvalgi dvigatelda qoladi — sinovimizda u
  tezroq chiqdi.
- **Yangilanish xavfsiz.** Sozlamalar, chatlar, xotira va kalitlar joyida qoladi; yangi dvigatelni yoqmaguningizcha
  hech narsa o'zgarmaydi.

0.6.1 da: kunlik so'rov limiti olib tashlandi, Lockdown tugmasi qo'shildi.

0.6.0 da: skill paketlari (ECC ichida), ishlatishdan oldin tekshiruv, himoya hook'lari, xavfsizlik tekshiruvi.

0.3.0 dan: Dictator ichidan yangilanadi (chat ro'yxati ostidagi tugma). 0.2.0 dan: shu versiyani bir marta qo'lda
o'rnating (ma'lumotlar saqlanadi).

### O'rnatish

1. Quyidagi **Assets** bo'limidan `Dictator-Setup-<versiya>.exe` ni yuklab oling va ishga tushiring
   (Windows 10 1809+ yoki Windows 11, 64-bit). O'rnatuvchi o'zbek, ingliz va rus tillarida ishlaydi.
2. O'rnatuvchi avval ruxsat so'raydi: "barcha foydalanuvchilar uchun" (UAC, tavsiya) yoki "faqat men uchun".
3. Keyin ketma-ket: **Ruxsatlar** (mikrofon, Windows bilan ochilish, uyqu, to'liq boshqaruv yoki Docker'da
   izolyatsiya) → **AI model** → **Nutq modeli** (Whisper) → **Kerakli qismlar** (Hermes agenti, GPU tezlashtirish,
   chuqur xotira, Docker Desktop, PATH, yorliq).
4. Qolganini o'zi rasmiy manbalardan yuklab oladi va tekshiradi: uv va Python 3.12 (SHA-256 qat'iy), kutubxonalar
   (`uv.lock` xeshlari), Visual C++ runtime (Microsoft imzosi), Hermes agenti, Whisper modeli, chuqur xotira, kerak
   bo'lsa Ollama va Docker Desktop. Internet tezligiga qarab 5–20 daqiqa.
5. Dictator birinchi ochilganda API kalit yoki ChatGPT'ga kirish so'raladi.

**SmartScreen:** o'rnatuvchi hali kod imzosiga ega emas. Windows "Windows protected your PC" desa,
*More info → Run anyway* ni tanlang. Faylni `SHA256SUMS.txt` bilan solishtiring:

```powershell
Get-FileHash .\Dictator-Setup-*.exe -Algorithm SHA256
```

**Jim o'rnatish (IT uchun):** `Dictator-Setup-<versiya>.exe /VERYSILENT /PROVIDER=chatgpt /WHISPER=auto /MODE=native`
— barcha parametrlar `installer/dictator.iss` boshida.

## English

### What's new in 0.8.0

- **Press Esc twice and the agent stops.** While the agent uses the PC, press Esc twice within a second and its
  work on the PC stops at once, a running PowerShell script included. Keys the agent presses itself don't count.
  Always on.
- **Touch the mouse or keyboard and the agent pauses.** It stops even halfway through typing, tells you what it did
  and what is left, and waits; your next message lets it go on. Your clicks in Dictator's own windows (the chat, an
  approval) don't count, and while the agent only runs a PowerShell script in the background you can keep working.
  Turn it off in **Settings → Windows → While the agent works**.
- **No passwords in screenshots.** Before a picture goes to the model, the window's password fields (UI Automation
  `IsPassword`) are painted black. When they can't be found, or can't be placed exactly on the picture (an old app
  Windows scales), no picture is taken at all.
- **Instant commands, no model.** A message like "scroll down", "next tab", "refresh", "minimize", "open Notepad"
  or "press ctrl+s" runs in milliseconds with no model request. In English, Uzbek and Russian; only when the whole
  message is such a command and only from you (the Dictator window or your own Telegram bot, voice notes too). An
  answer to the agent's question ("go ahead", "refresh it") is never one: it goes to the model. It goes to the
  window behind Dictator. Your **Allow / Ask / Never** rules and approvals apply as before; with
  Lockdown on they don't run. Turn them off in the same section.

0.7.0 was not released on its own: its changes are in this release too.

### What's new in 0.7.0

- **Faster work in Windows apps.** The agent spent nearly all its time on round trips to the model, not on the
  actions. In our measurement, minimizing, maximizing and moving one Notepad window took 25 model requests and
  about 70 seconds; the actions themselves took under a second. Now:
  - **No search first.** The agent knows its Windows tools from the start and calls them directly: 2–3 requests
    fewer on every message.
  - **Many steps in one call.** Up to 12 actions run in order and stop at the first one that fails.
  - **Buttons by name.** It clicks "Save" by its name instead of reading the whole window first. If two controls
    match, it doesn't guess.
  - **The answer says what changed.** Each action returns the window's state, a dialog that opened and the
    control's state, so no second look is needed.
  - **Smarter waiting.** It goes on as soon as the window settles, with no fixed pause.

  The same task should now fit in 3–4 requests (how many seconds that saves depends on your model's speed). Every
  step still passes your **Allow / Ask / Never** rule and approval, exactly as before.
- **Native engine** (`dictator-native.exe`) — a small separate program written in Rust for the dictation shortcut,
  the microphone, pasting, keys and mouse, UI Automation and Whisper. Measured: it answers a key press in 2–7
  microseconds (a busy app no longer affects the shortcut) and reads a large window about 1.5 times faster
  (73 → 48 ms). **Off at first**: turn it on in **Settings → Dictation → Native engine**, where its state and a
  Retry button are shown; the *Advanced* fold sets each part on its own. If it fails or is switched off, Dictator
  keeps working the old way. Whisper stays on the previous engine in *Automatic*: it was faster in our tests.
- **A safe update.** Settings, chats, memory and keys stay where they are; nothing changes until you turn the new
  engine on.

In 0.6.1: no daily request limit, and a Lockdown switch.

In 0.6.0: skill packs (ECC built in), checks before use, protective hooks, a security check.

Coming from 0.3.0: Dictator updates from inside the app (the button under the chat list). Coming from 0.2.0: install
this version once by hand (your data is kept).

### Installation

1. Download `Dictator-Setup-<version>.exe` from **Assets** below and run it (Windows 10 1809+ or Windows 11,
   64-bit). The installer speaks Uzbek, English and Russian.
2. It first asks for access: "for all users" (UAC prompt, recommended) or "only for me".
3. Then, in order: **Permissions** (microphone, start with Windows, keep awake, full control or Docker isolation) →
   **AI model** → **Speech model** (Whisper) → **Required components** (Hermes agent, GPU acceleration, deep memory,
   Docker Desktop, PATH, shortcut).
4. Everything else is downloaded and verified from the official sources without further questions: uv and
   Python 3.12 (pinned SHA-256), the libraries (`uv.lock` hashes), the Visual C++ runtime (Microsoft signature), the
   Hermes agent, the Whisper model, deep memory, and Ollama and Docker Desktop if chosen. 5–20 minutes depending on
   your connection.
5. The API key or ChatGPT sign-in is asked when Dictator first opens.

**SmartScreen:** the installer is not code-signed yet. If Windows says "Windows protected your PC", choose
*More info → Run anyway*. Compare the file with `SHA256SUMS.txt`:

```powershell
Get-FileHash .\Dictator-Setup-*.exe -Algorithm SHA256
```

**Silent install (IT):** `Dictator-Setup-<version>.exe /VERYSILENT /PROVIDER=chatgpt /WHISPER=auto /MODE=native`
— all options are listed at the top of `installer/dictator.iss`.

## Русский

### Что нового в 0.8.0

- **Дважды нажмите Esc, и агент остановится.** Пока агент управляет компьютером, дважды нажмите Esc в пределах
  секунды, и его работа на компьютере сразу прекратится, вместе с запущенным скриптом PowerShell. Клавиши, которые
  нажимает сам агент, не считаются. Включено всегда.
- **Тронули мышь или клавиатуру — агент на паузе.** Он останавливается даже посреди набора текста, говорит, что
  сделал и что осталось, и ждёт; ваше следующее сообщение разрешает продолжить. Нажатия в окнах Dictator (чат,
  подтверждение) не считаются, а пока агент только выполняет скрипт PowerShell в фоне, можно спокойно работать. Выключается в **Настройки → Windows → Пока агент работает**.
- **Пароли не попадают в снимки экрана.** Прежде чем снимок уйдёт к модели, поля паролей окна (UI Automation
  `IsPassword`) закрашиваются чёрным. Если их не удаётся найти или точно разместить на снимке (старое приложение,
  которое масштабирует Windows), снимок не делается вовсе.
- **Быстрые команды без модели.** Сообщение вроде «прокрути вниз», «следующая вкладка», «обнови страницу», «сверни окно», «открой
  блокнот» или «нажми ctrl+s» выполняется за миллисекунды, без запроса к модели. На русском, узбекском и
  английском; только когда всё сообщение — такая команда, и только от вас (окно Dictator или ваш Telegram-бот,
  голосовые тоже). Ответ на вопрос агента («вперёд», «обнови», «вниз») командой не считается и уходит модели. Команда идёт
  в окно за Dictator. Правила **Разрешить / Спрашивать / Никогда** и подтверждения
  действуют как раньше; при включённом Lockdown команды не работают. Выключаются в том же разделе.

Версия 0.7.0 отдельно не выходила: её изменения тоже в этом выпуске.

### Что нового в 0.7.0

- **Работа в приложениях Windows стала быстрее.** Почти всё время агент тратил не на действия, а на обращения к
  модели. По нашим измерениям, чтобы свернуть, развернуть и передвинуть одно окно Блокнота, понадобилось 25
  запросов к модели и около 70 секунд; сами действия заняли меньше секунды. Теперь:
  - **Без поиска.** Агент с самого начала знает свои инструменты Windows и вызывает их напрямую: на 2–3 запроса
    меньше в каждом сообщении.
  - **Много шагов за один вызов.** До 12 действий выполняются по порядку и останавливаются на первой ошибке.
  - **Кнопки по названию.** Он нажимает «Сохранить» по названию и не читает ради этого всё окно. Если подходят
    два элемента, он не угадывает.
  - **Ответ говорит, что изменилось.** Каждое действие возвращает состояние окна, открывшийся диалог и состояние
    элемента, повторная проверка не нужна.
  - **Точное ожидание.** Агент продолжает, как только окно успокоилось, без фиксированной паузы.

  Та же задача теперь должна укладываться в 3–4 запроса (сколько секунд это сэкономит, зависит от скорости вашей
  модели). Каждый шаг по-прежнему проходит ваше правило **Разрешить / Спрашивать / Никогда** и подтверждение.
- **Быстрый движок** (`dictator-native.exe`) — небольшая отдельная программа на Rust для горячей клавиши диктовки,
  микрофона, вставки текста, клавиатуры и мыши, UI Automation и Whisper. Измерено: на нажатие клавиши он отвечает
  за 2–7 микросекунд (занятость приложения больше не влияет на горячую клавишу), а большое окно читает примерно в
  1,5 раза быстрее (73 → 48 мс). **Сначала выключен**: включается в **Настройки → Диктовка → Быстрый движок**, там
  же состояние и кнопка «Повторить»; в разделе «Дополнительно» каждая часть настраивается отдельно. Если он
  сломается или его выключат, Dictator продолжит работать по-старому. Whisper в режиме «Автоматически» остаётся на
  прежнем движке: в наших тестах он оказался быстрее.
- **Безопасное обновление.** Настройки, чаты, память и ключи остаются на месте; ничего не меняется, пока вы не
  включите новый движок.

В 0.6.1: убран дневной лимит запросов, добавлен переключатель Lockdown.

В 0.6.0: пакеты навыков (ECC встроен), проверка перед использованием, защитные хуки, проверка безопасности.

С версии 0.3.0: Dictator обновляется из приложения (кнопка под списком чатов). С версии 0.2.0: установите эту
версию один раз вручную (данные сохранятся).

### Установка

1. Скачайте `Dictator-Setup-<версия>.exe` из раздела **Assets** ниже и запустите его (Windows 10 1809+ или
   Windows 11, 64-бит). Установщик работает на узбекском, английском и русском.
2. Сначала он запрашивает доступ: «для всех пользователей» (запрос UAC, рекомендуется) или «только для меня».
3. Затем по порядку: **Разрешения** (микрофон, запуск вместе с Windows, без сна, полный доступ или изоляция в
   Docker) → **AI-модель** → **Модель речи** (Whisper) → **Необходимые компоненты** (агент Hermes, ускорение на GPU,
   глубокая память, Docker Desktop, PATH, ярлык).
4. Всё остальное установщик сам, больше ничего не спрашивая, скачивает из официальных источников и проверяет: uv и
   Python 3.12 (фиксированный SHA-256), библиотеки (хеши из `uv.lock`), среду Visual C++ (подпись Microsoft), агента
   Hermes, модель Whisper, глубокую память, а при выборе — Ollama и Docker Desktop. 5–20 минут в зависимости от
   скорости интернета.
5. API-ключ или вход в ChatGPT спрашиваются при первом запуске Dictator.

**SmartScreen:** у установщика пока нет цифровой подписи. Если Windows пишет «Windows protected your PC», выберите
*More info → Run anyway*. Сверьте файл с `SHA256SUMS.txt`:

```powershell
Get-FileHash .\Dictator-Setup-*.exe -Algorithm SHA256
```

**Тихая установка (для IT):** `Dictator-Setup-<версия>.exe /VERYSILENT /PROVIDER=chatgpt /WHISPER=auto /MODE=native`
— все параметры перечислены в начале `installer/dictator.iss`.
