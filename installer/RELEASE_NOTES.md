**[O'zbekcha](#ozbekcha) · [English](#english) · [Русский](#русский)**

**Sayt · Website · Сайт: [diktator.uz](https://diktator.uz)**

**Privacy:** [PRIVACY.md](https://github.com/sarvarbekabdupattoyev/dictator-win/blob/main/PRIVACY.md)

## O'zbekcha

<!-- DRAFT, not released: fold into the next version's notes and delete this comment -->
### Keyingi versiyada (qoralama)

- **Tezkor dvigatel** (`dictator-native.exe`) — qisqartma, mikrofon, joylashtirish, oynalarni boshqarish va Whisper
  uchun alohida kichik dastur. Dastlab o'chiq: **Sozlamalar → Diktovka → Tezkor dvigatel** da yoqiladi, holati va
  «Qayta urinish» tugmasi shu yerda; «Qo'shimcha» bo'limida har bir qism alohida sozlanadi. U ishlamasa, Dictator
  avvalgi usulda ishlaydi.

### 0.6.1 da nimalar yangi

- **Kunlik so'rov limiti olib tashlandi.** Dictator endi kuniga ma'lum sondan keyin AI so'rovlarini to'xtatmaydi
  («Dictator daily limit of 100 AI requests is used up» xatosi chiqmaydi). **Sozlamalar → Model** da bugun nechta
  so'rov o'tgani ko'rinib turadi, xolos.
- **Lockdown tugmasi** — **Sozlamalar → Agent kompyuteri → Lockdown**. Dictator saqlangan xavfsizlik
  sozlamalarini tekshira olmasa (masalan, eski versiya ishga tushganda), eng qattiq sozlamalar qo'llanadi va
  Lockdown yoqiladi. Shu paytgacha uni ilovada o'chirib bo'lmas edi, shuning uchun bypass permissions o'zi o'chib
  qolardi. Endi Lockdown'ni o'chirsangiz, internet va avtomatik tasdiqlash avvalgi holatiga qaytadi.
- **Bypass Lockdown ostida.** Lockdown yoqilgan paytda bypass'ni yoqsangiz (sozlamalarda yoki chatdagi ⚡
  menyusida), Dictator buni aytadi va Lockdown'ni ham o'chiradi. Windows boshqaruvidagi «qulf paytida ishlash»
  tekshiruvi sababini — Lockdown'ni — ko'rsatadi.
- **Tuzatish.** Agent kompyuteri sahifasida (yoki agent orqali) yoqilgan internet va avtomatik tasdiqlash endi
  saqlanib qoladi; oldin xavfsizlik tekshiruvi ularni keyinroq qaytarib o'chirib qo'yishi mumkin edi.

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

<!-- DRAFT, not released: fold into the next version's notes and delete this comment -->
### Next version (draft)

- **Native engine** (`dictator-native.exe`) — a small separate program for the shortcut, microphone, pasting,
  window control and Whisper. Off at first: turn it on in **Settings → Dictation → Native engine**, where its state
  and a Retry button are shown; the *Advanced* fold sets each part on its own. If it fails, Dictator keeps working
  the old way.

### What's new in 0.6.1

- **No daily request limit.** Dictator no longer stops AI requests after a number per day (no more "Dictator daily
  limit of 100 AI requests is used up"). **Settings → Model** still shows how many requests went through today.
- **A Lockdown switch** in **Settings → Agent computer → Lockdown**. When Dictator can't verify its saved security
  settings (for example after an older version ran), it applies the strictest settings, which turn Lockdown on.
  Until now nothing in the app could turn it off again, so bypass permissions kept switching itself off. Turning
  Lockdown off brings internet and auto-approve back to how they were.
- **Bypass under Lockdown.** Turning bypass on while Lockdown is on (in settings or in a chat's ⚡ menu) says so and
  turns Lockdown off with it. Windows control's "work while locked" check names Lockdown as the reason.
- **Fix.** Internet and auto-approve turned on in Agent computer (or by the agent) now stay on; before, the security
  check could turn them back off later.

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

<!-- DRAFT, not released: fold into the next version's notes and delete this comment -->
### В следующей версии (черновик)

- **Быстрый движок** (`dictator-native.exe`) — небольшая отдельная программа для горячих клавиш, микрофона,
  вставки текста, управления окнами и Whisper. Сначала выключен: включается в **Настройки → Диктовка → Быстрый
  движок**, там же состояние и кнопка «Повторить»; в разделе «Дополнительно» каждая часть настраивается отдельно.
  Если он сломается, Dictator продолжит работать по-старому.

### Что нового в 0.6.1

- **Нет дневного лимита запросов.** Dictator больше не останавливает AI-запросы после определённого числа за день
  (ошибки «Dictator daily limit of 100 AI requests is used up» больше нет). В **Настройки → Модель** по-прежнему
  видно, сколько запросов прошло сегодня.
- **Переключатель Lockdown** — **Настройки → Компьютер агента → Lockdown**. Если Dictator не может проверить
  сохранённые настройки безопасности (например, после запуска старой версии), он применяет самые строгие настройки
  и включает Lockdown. До сих пор выключить его в приложении было нельзя, поэтому bypass permissions сам
  выключался. Теперь при выключении Lockdown интернет и автоподтверждение возвращаются к прежнему состоянию.
- **Bypass при Lockdown.** Если включить bypass при включённом Lockdown (в настройках или в меню ⚡ чата), Dictator
  скажет об этом и выключит Lockdown. Проверка «работа при блокировке» в «Управление Windows» называет причину —
  Lockdown.
- **Исправление.** Интернет и автоподтверждение, включённые в «Компьютер агента» (или агентом), теперь
  сохраняются; раньше проверка безопасности могла позже их выключить.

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
