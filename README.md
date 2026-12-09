# Hisobchi — Kassa, Nakladnoy, Qassob/Norin AI va Hisobot Tizimi

> **Joriy versiya:** `v1.2.10`  
> **Platformalar:** Android ilova (Play Market va to'g'ridan-to'g'ri o'rnatish), Telegram Web Mini App, Telegram Bot, Ma'lumotlar bazasi (PostgreSQL / SQLite).

**Hisobchi** — do'kon va savdo nuqtalarida kunlik naqd pul aylanmasi, ta'minotchi nakladnoylari, qarz/nasiya jarayonlari, kassa sverkalari, YesPOS mahsulotlar katalogi, kunlik Prixod (`ITOG`), shuningdek **Qassob** va **Norin** bo'limlarining AI orqali rasm/chek tahlili hamda Excel/PDF hisobotlarini yagona ekotizimda boshqaruvchi tizim.

---

## Tizim Arxitekturasi

Barcha interfeyslar (Android ilova, Telegram Mini App va Telegram Bot) bitta markaziy tizim va yagona ma'lumotlar bazasi orqali real vaqtda sinxron ishlaydi.

```mermaid
flowchart TD
    subgraph UI["Foydalanuvchi Interfeyslari"]
        APK["Mobil Ilova (Flutter: Android)"]
        WEB["Telegram Web Mini App (Flutter Web)"]
        BOT["Telegram Bot (Shaxsiy chat)"]
    end

    subgraph CORE["Markaziy Tizim (Python)"]
        ENGINE["Biznes Mantiq va Kassa Hisob-Kitobi"]
        AI["AI Ko'rish va Ovoz Moduli\n(Nakladnoy / Qassob jadvali / Norin cheklari)"]
        EXPORT["Hujjat Generatori\n(Excel .xlsx / PDF Akt-Sverka / Zaxira)"]
        SCHED["Rejali Vazifalar\n(Kunlik hisobot / 180 kunlik rasm tozalash / Backup)"]
    end

    subgraph DATA["Ma'lumotlar va Tashqi Bog'lanishlar"]
        DB[("Ma'lumotlar Bazasi\n(SQLAlchemy + Alembic)")]
        YESPOS["YesPOS Katalogi\n(Faqat o'qish / Kesh)"]
        GROUPS["5 ta Telegram Guruhi\n(Nakladnoy • Prixod • Kassa • Qassob • Norin)"]
    end

    APK --> ENGINE
    WEB --> ENGINE
    BOT --> ENGINE
    ENGINE <--> DB
    ENGINE --> AI
    ENGINE --> EXPORT
    ENGINE --> YESPOS
    ENGINE <--> GROUPS
    SCHED --> DB
    SCHED --> GROUPS
```

---

## Asosiy Imkoniyatlar

| Bo'lim | Nimalarni bajaradi |
| :--- | :--- |
| **Kunlik Kassa va Smena** | Kechadan qoldiq, `Pul oldim` (olish va qaytarish), `Kassa` (qarz olish va qaytarish), `Xarajat`, smena yopishdan oldingi xavf tekshiruvi va qo'lda sanalgan pul farqini hisoblaydi. |
| **5 Xil To'lov Turi** | `Naqd`, `Karta`, `O'tkazma` (perechesleniya), `Kassa` (qo'ldagi balansdan ayrilmasdan kassaga qarz sifatida yoziladi) va `Qarzga`. `Kassaga qaytarish` qilinganda qoplangan `Kassa` nakladnoylari avtomatik `Naqd` ga o'tadi. |
| **Qarzlar Jarayoni (Asl sana → To'langan sana)** | Biror sanada qarzga olingan nakladnoy keyingi kunda to'langanda asl sanadan yo'qolib ketmaydi: asl kun tarixida `Qarz edi → <sana> da to'landi` ko'rinishida (o'sha kun kassasini o'zgartirmasdan), to'langan kunda esa `<asl sana> qarzi → <sana> to'landi` bo'lib turadi. |
| **Amallar Statistikasi va Filtrlar** | `Barchasi` tanlanganda tepada to'lov turlari bo'yicha ulush chizig'i, `Bugungi naqd`, `Eski qarz to'landi`, `Qarz edi → keyin to'landi`, `Umumiy naqd` va `Umumiy jami` ko'rsatiladi; barcha to'lov turlari va qarz jarayonlari bo'yicha tezkor filtrlar mavjud. |
| **Kassa Sverkasi va Tahlil** | Kun davomida balansni o'zgartirmaydigan oraliq sverkalar, kun yopish sverkalari tarixi (sahifalash bilan), `Pul qayerga ketdi` kartasi, bosib yig'indi chiqaruvchi `Hisoblash` kalkulyatori va xodimlar kesimidagi faoliyat hisoboti. |
| **Ta'minotchilar va Nasiya** | Postavshiklar reyestri, lotin/kirill sinxron qidiruv, o'xshash nomlarni birlashtirish (`Merge`), qaytarish (`Undo`), ajratish (`Split`), qisman/to'liq qarz yopish va PDF akt-sverka. |
| **YesPOS Mahsulotlar Katalogi** | YesPOS katalogidan faqat o'qish rejimida mahsulotlar, kategoriyalar, artikul, narx va qoldiqlarni keshlab saqlaydi hamda tezkor qidiruv beradi. |
| **Prixod (`ITOG`) Hisoboti** | YesPOS prixod jadvali (`.csv` / `.xlsx`) yoki qo'lda yozilgan matndan doimiy ta'minotchilar, karta va eski sanalarni ajratib kunlik `ITOG` hisobotini tayyorlaydi. |
| **Qassob Prixod (AI Jadval → Excel)** | Qassoblarning Mol (`qo'vurg'a`, `qo'l`, `son`) va Qo'y jadvali rasmini AI orqali o'qib, faqat `Xom mol go'sht` va `Xom qo'y go'sht` kategoriyasidagi YesPOS artikullariga bog'laydi, jadval matematikasini tekshiradi va tayyor yozma ro'yxat + 2 varaqli `.xlsx` chiqaradi (kassa balansiga tegmaydi). Shaxsiy chatdan ham, alohida `Qassoblar guruhi`dan (ON/OFF tugmasi bilan) ham ishlaydi. |
| **Norin Prixod (AI Chek → Kelish Tani + Excel)** | `PLU 77` (`Norin ot go'shti`) va `PLU 78` (`Norin mol go'shti`) tarozi cheklarini (bitta, bir nechta, albom yoki daftarga yopishtirilgan sahifani) o'qiydi. Chekdagi sotuv summasini hisoblamasdan, faqat og'irlik × sozlanadigan **kelish tani** (o'zgartirish mumkin) bo'yicha kunlik yig'indi, yozma hisobot va `.xlsx` tayyorlaydi (kassa balansiga tegmaydi). Shaxsiy chatdan ham, alohida `Norin guruhi`dan (ON/OFF tugmasi bilan) ham ishlaydi. |
| **Rasm Ishonchliligi va 6 Oylik Kesh** | Telegram guruhga rasm yuborishda 3 martalik qayta urinish; Telegramda nusxasi mavjud eski lokal rasmlarni 180 kundan so'ng avtomatik tozalab xotirani tejash. |
| **Oflayn Rejim va Duplikat Himoyasi** | Internetsiz holatda amallarni lokal navbatda saqlash, aloqa tiklanganda avtomatik sinxronlash va takroriy yozilishlardan himoyalash. |

---

## Kassa Hisob-Kitob Qoidalari

Har bir smena uchun qo'lda qolishi kerak bo'lgan naqd pul quyidagi formula bo'yicha hisoblanadi:

- **Jami kirim (qo'ldagi manba):**  
  `Kechadan qoldiq + Pul oldim − Pul oldimdan qaytarilgan + Kassadan qarz − Kassaga qaytarilgan`
- **Qo'lda qolishi kerak (Naqd):**  
  `Jami kirim − Naqd nakladnoylar − Boshqa xarajatlar`
- **Naqdsiz va qarz amallari:**
  - `Karta`, `O'tkazma`, `Kassa` va `Qarzga` nakladnoylar qo'ldagi naqd puldan ayrilmaydi.
  - `Kassa` orqali to'langan nakladnoylar kassaga qarz qoldig'iga qo'shiladi; `Kassaga qaytarish` qilinganda qoplangan nakladnoylar avtomatik `Naqd` ga o'tadi va balans ikki marta ayirilmaydi.
  - **Qassob Prixod** va **Norin Prixod** AI hujjat generatorlari faqat yozma ro'yxat va Excel (`.xlsx`) tayyorlaydi — kunlik kassa qoldig'iga avtomatik ta'sir qilmaydi.

---

## 5 ta Telegram Guruhi Boshqaruvi

Har bir guruh Telegram Bot yoki ilova ichidagi **Guruhlar sozlamalari** orqali 1 bosishda bog'lanadi:

1. **Nakladnoy guruhi** — tasdiqlangan nakladnoylar rasmi, kunlik tartib raqami (`#ID / tartib`) va tahrirlar sinxron yuboriladi.
2. **Prixod (`ITOG`) guruhi** — kunlik tayyor `ITOG` hisobotlari yuboriladi.
3. **Kassa / Rahbariyat guruhi** — kun yopish hisobotlari, sverka natijalari va kunlik avto-hisobotlar tushadi.
4. **Qassoblar guruhi (ON/OFF)** — yoqilganda guruhga tashlangan go'sht kirim jadvali rasmidan avtomatik artikulli yozma ro'yxat va Excel chiqaradi (oddiy chat rasmlarida jim turadi).
5. **Norin guruhi (ON/OFF)** — yoqilganda guruhga tashlangan Norin tarozi cheklari (yoki daftar rasmi) dan kunlik yig'indi, yozma ro'yxat va Excel chiqaradi (oddiy chat rasmlarida jim turadi).

---

## Loyiha Tuzilmasi

```text
Hisobot_bot_and_integratsiya_yespos/
├── main.py                         # Asosiy ishga tushirish nuqtasi (Bot + Backend + Scheduler)
├── config.py                       # Muhit konfiguratsiyasini yuklovchi
├── requirements.txt                # Asosiy Python kutubxonalari
├── Dockerfile                      # Konteyner obrazi
├── docker-compose.yml              # Xizmatlar orkestratsiyasi
├── alembic.ini                     # Baza migratsiya sozlamasi
├── alembic/
│   └── versions/                   # Baza sxemasi migratsiyalari (0001..0008)
│
├── database/                       # Ma'lumotlar bazasi qatlami
│   ├── models.py                   # Jadvallar (Smena, Kassa, Sverka, Nakladnoy, Qarz, Prixod, Norin va b.)
│   ├── crud.py                     # Balans hisob-kitoblari, qarz jarayonlari va barcha CRUD amallari
│   ├── session.py                  # Asinxron baza ulanishi va idempotent sxema yangilash
│   └── sync_state.py               # Jonli sinxronizatsiya holati
│
├── api/                            # Mobil va Web ilova uchun backend xizmati
│   ├── app.py                      # Asosiy biznes so'rovlarni qayta ishlash va idempotency
│   ├── auth.py                     # Bir martalik kirish kodi, sessiya tokenlari va kirish nazorati
│   ├── deps.py                     # Guruh sinxronizatsiyasi, rasm keshi va blokirovkalar
│   └── schemas.py                  # Kiruvchi va chiquvchi ma'lumotlar validatsiyasi
│
├── bot/                            # Telegram Bot qatlami
│   ├── auth.py                     # Rollar tizimi (Admin, Kassir, Ko'ruvchi)
│   ├── middlewares.py              # Xodimlar ismini avtomatik saqlash
│   ├── keyboards.py                # Asosiy va inline tugmalar
│   ├── states.py                   # Suhbat bosqichlari (FSM)
│   ├── storage.py                  # Tezkor keshli FSM xotirasi
│   └── handlers/
│       ├── navigation.py           # Asosiy menyu va bekor qilish
│       ├── wallet_nakladnoy.py     # Kassa, nakladnoy, 5 to'lov turi, sverka va kun yopish
│       ├── nasiya.py               # Ta'minotchilar nasiya daftari
│       ├── prixod_itog.py          # Kunlik Prixod (ITOG) tayyorlash
│       ├── qassob_prixod.py        # Qassob jadvali AI o'qish va guruh avto-o'qish
│       ├── norin_prixod.py         # Norin cheklari AI o'qish, kelish tani va guruh avto-o'qish
│       ├── settings_groups.py      # 5 ta guruhni ulash, ON/OFF boshqaruv, arxiv va sozlamalar
│       ├── admin_tools.py          # Statistika, xodimlar hisoboti, rollar, audit va zaxira
│       └── apk_link.py             # Ilovani bog'lash kodi va qurilmalar nazorati
│
├── services/                       # Tahlil va hujjat servislari
│   ├── gemini_ai.py                # AI rasm va ovoz tahlili hamda o'zbekcha summa parseri
│   ├── qassob_prixod.py            # Qassob jadvali -> YesPOS artikul + Excel generatori
│   ├── norin_prixod.py             # Norin cheklari -> kelish tani hisob + Excel generatori
│   ├── prixod_parser.py            # YesPOS jadval va matnli ITOG parseri
│   ├── yespos_client.py            # YesPOS mahsulotlar katalogi (faqat o'qish va kesh)
│   ├── excel_export.py             # Kunlik, davriy, sverka va prixod Excel hisobotlari
│   ├── pdf_sverka.py               # Ta'minotchilar uchun PDF akt-sverka
│   ├── backup.py                   # Ma'lumotlar bazasi zaxira nusxasi
│   └── scheduler.py                # Kunlik avto-hisobot va 180 kunlik rasm keshini tozalash
│
├── scripts/
│   └── restore_backup.py           # Zaxira nusxadan tiklash vositasi
│
├── tests/
│   └── test_all.py                 # 61 ta avtomatik backend testi
│
├── build_aab.ps1                   # Play Market (.aab) yig'ish skripti
├── build_apk.ps1                   # To'g'ridan-to'g'ri Android (.apk) yig'ish skripti
├── build_web.ps1                   # Telegram Web Mini App yig'ish skripti
│
└── mobile/                         # Flutter Android va Web Ilova
    ├── pubspec.yaml                # Paketlar va ilova versiyasi
    ├── assets/                     # Ilova logotipi va 3D moliya ikonkalari
    ├── android/                    # Android (play / direct) sozlamalari
    ├── web/                        # Web Mini App resurslari
    ├── lib/
    │   ├── main.dart               # Asosiy ekranlar, filtrlar, Qassob/Norin oynalari va sozlamalar
    │   ├── widgets.dart            # Balans kartasi, pastki menyu, analitika va bildirishnomalar
    │   ├── widgets_3d.dart         # 3D kirish ekrani va vizual elementlar
    │   ├── shift_breakdown.dart    # "Pul qayerga ketdi" kartasi va "Hisoblash" kalkulyatori
    │   ├── staff_report.dart       # Xodimlar bo'yicha faoliyat hisoboti
    │   ├── recent_actions.dart     # Oxirgi amallar lentasi
    │   ├── close_check.dart        # Smena yopishdan oldingi xavf tekshiruvi
    │   ├── custom_camera.dart      # Hujjat skaneri va ko'p sahifali yopishtirish
    │   ├── offline_sync.dart       # Oflayn navbat va takroriy yuborishdan himoya
    │   ├── security.dart           # Salted SHA-256 PIN himoyasi va xavfsiz ulanish nazorati
    │   ├── api_client.dart         # Backend bilan bog'lanish va lokal kesh
    │   ├── platform_bridge*.dart   # Android va Web platforma ko'prigi
    │   ├── theme.dart              # Yorug' va Tungi (Obsidian) dizayn tokenlari
    │   └── version.dart            # Joriy ilova versiyasi
    └── test/
        └── widget_test.dart        # 52 ta avtomatik Flutter UI va mantiq testi
```

---

## Mobil Ilova Bo'limlari

1. **Dashboard** — Asosiy balans kartasi (`Pul oldim`, `Kassa`, `Xarajat`), `Pul qayerga ketdi` tafsiloti, oxirgi amallar, xarajatlar taqsimoti va davriy grafiklar.
2. **Amallar** — Kunlik nakladnoylar, tezkor `Sverka`, `Mahsulotlar`, `Skaner`, `Arxiv` va `Hisoblash` tugmalari, `Barchasi` statistikasi (bugungi naqd, eski qarz to'landi, qarz edi → to'landi, umumiy jami), to'lov turi va qarz jarayonlari filtrlari.
3. **Ta'minotchilar** — Postavshiklar profili, birlashtirish (`Merge`), qaytarish (`Undo`), ajratish (`Split`), ochiq qarzlar, qisman/to'liq yopish va PDF akt-sverka.
4. **Smena** — Kassa sverkasi (oraliq va asosiy), kupyura kalkulyatori, xavfsiz smena yopish, Excel hisobotlar, Smenalar arxivi, `Prixod (ITOG)`, `Qassob Prixod`, `Norin Prixod` va YesPOS mahsulotlar katalogi.

---

## Xavfsizlik Tamoyillari

> [!IMPORTANT]
> Hech qanday server manzili, IP, maxfiy kalit, token, parol yoki imzolash fayli repozitoriyga **qo'shilmaydi** — barcha maxfiy sozlamalar `.gitignore` orqali qat'iy ajratilgan va faqat lokal muhitda saqlanadi.

- **Qurilma himoyasi:** Android ilovada sessiya ma'lumotlari tizim Keystore orqali shifrlanadi, tizim avto-zaxiralashi (`allowBackup`) o'chirilgan; ilova ichida hech qanday maxfiy xizmat kaliti saqlanmaydi.
- **Kirish va rollar nazorati:** Rollar (`Admin`, `Kassir`, `Ko'ruvchi`) qat'iy ajratilgan; bir martalik vaqtinchalik kod orqali ulanish, 4 xonali PIN (tuzlangan SHA-256 + xato urinishda blokirovka), biometrika hamda skrinshotdan himoya (`FLAG_SECURE`) yoqilgan.
- **Tarmoq va yig'ma himoyasi:** Faqat shifrlangan HTTPS aloqa ruxsat etiladi; reliz yig'malarida kod obfuskatsiyasi va R8 optimizatsiyasi qo'llaniladi; Play Market versiyasida ortiqcha ruxsatlar olib tashlangan.
- **Moliyaviy aniqlik va duplikat himoyasi:** Barcha yozish amallari yagona idempotency kaliti, foydalanuvchi bo'yicha blokirovka va oflayn→onlayn tekshiruv orqali ikki marta yozilishidan himoyalangan.

---

## Mahalliy Tekshiruv va Testlar

```powershell
# Backend avtomatik testlari (61 ta test)
python -m pytest -q

# Flutter statik tahlil va widget testlari (52 ta test)
cd mobile
flutter analyze
flutter test
```

> [!NOTE]
> Tizimni lokal ishga tushirish uchun `.env.example` namunasidan foydalanib shaxsiy lokal konfiguratsiya faylini yarating va uni hech qachon Git repozitoriyga yuklamang.
