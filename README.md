# WORD Bot: wolne terminy egzaminu praktycznego (info-kierowca.pl)

Bot sprawdza zwolnione terminy w Twoim WORD i pisze na Telegram. Sam rezerwuje pasujący termin do kroku „Potwierdzenie”, a Ty masz potem 30 minut na płatność.

Co zmieniło się w serwisie i dlaczego bot wygląda tak, a nie inaczej: [BADANIA.md](BADANIA.md).

## 1. Telegram (jednorazowo)

1. W Telegramie napisz do **@BotFather** → `/newbot` → podaj nazwę. Dostaniesz **token** (np. `123456:ABC...`).
2. Napisz cokolwiek do swojego nowego bota (np. `hej`).
3. Otwórz w przeglądarce `https://api.telegram.org/bot<TOKEN>/getUpdates`. W odpowiedzi znajdź `"chat":{"id":123456789` – to Twój **chat ID**.
4. Wpisz token i chat ID na górze `word_bot.py` (`TELEGRAM_TOKEN`, `CHAT_ID`).

## 2. Ustawienia w `word_bot.py`

- `ORGANIZATION_ID`: id WORD, **w którym jest Twój profil PKK** (w innym rezerwacja się nie uda). 60 = WORD Szczecin. Nie wiesz, jakie masz id? Ustaw `None`, a bot po zalogowaniu wypisze listę i zapyta.
- `CATEGORY`: zostaw `None`, bot weźmie kategorię z profilu PKK.
- `termin_graniczny()`: do kiedy termin jest „pilny” (rezerwacja + Telegram). Domyślnie koniec przyszłego tygodnia.
- `GODZINA_OD` / `GODZINA_DO`: dopuszczalne godziny egzaminu.
- `AUTO_REZERWACJA = False`: tylko powiadomienia, bez rezerwowania.
- `PLATNOSC_BLIK = True`: po rezerwacji możesz wysłać botowi na Telegramie kod BLIK, a bot sam zapłaci (szczegóły niżej).
- `CISZA_OD` / `CISZA_DO`: np. `"23:00"` i `"07:00"`. Jeśli sesja wygaśnie w nocy, bot nie będzie wysyłał kodów QR do rana. W tym czasie nie sprawdza terminów.

## 3. Instalacja (Windows, Python 3.12+)

```bash
pip install playwright
```

```bash
python -m playwright install chromium
```

## 4. Najpierw próba (zalecane)

```bash
python word_bot.py --proba
```

Bot loguje się, przechodzi formularz rezerwacji do podsumowania na najpóźniejszym dostępnym terminie i się zatrzymuje. Tworzenie rezerwacji jest zablokowane, więc nic nie zostanie zarezerwowane. Jeśli coś nie zadziała, zrzut ekranu będzie w folderze `zrzuty/`.

### Analiza kodu strony (jednorazowo, przyspieszy rezerwację)

```bash
python word_bot.py --analiza
```

Po zalogowaniu bot zapisze do `analiza_frontendu.txt` fragmenty publicznego kodu strony, które tworzą rezerwację. Plik nie zawiera danych osobowych. Prześlij go, a dopiszemy rezerwację jednym requestem zamiast klikania formularza.

## 5. Uruchomienie

```bash
python word_bot.py
```

- Otworzy się okno Chromium. Zaloguj się mObywatelem: zeskanuj QR z ekranu albo użyj kodu z Telegrama.
- **Nie otwieraj info-kierowca.pl w drugiej karcie tego okna.** Serwis blokuje drugą kartę. Na telefonie albo w innej przeglądarce możesz.
- Serwis kończy sesję **ok. godzinę po zalogowaniu**. Bot wyśle wtedy na Telegram nowy kod QR i kod tekstowy (mObywatel → Kod QR → Zeskanuj kod QR → Wpisz kod).
- Komputer nie może zasnąć: Ustawienia → System → Zasilanie → Uśpienie: Nigdy (przy zasilaniu). Ekran może się wyłączać.

### Komendy na Telegramie

| Komenda | Działanie |
|---|---|
| `/status` | tryb, limit zapytań, rezerwacja |
| `/pauza` / `/wznow` | wstrzymaj / wznów autorezerwację (powiadomienia działają dalej) |
| `123456` albo `/blik 123456` | kod BLIK do opłacenia trzymanej rezerwacji |
| `/zaplacone` | zapłaciłam: od teraz tylko powiadomienia o wcześniejszych terminach |
| `/szukaj` | szukaj i rezerwuj od nowa |

### Po rezerwacji

Na Telegram przyjdzie „Zarezerwowano ... zapłać do HH:MM”. Masz trzy możliwości:

1. **BLIK przez bota:** wygeneruj kod w aplikacji banku i wyślij go botowi (same cyfry). Bot przejdzie do płatności, wybierze BLIK i wpisze kod. Potem przyjdzie powiadomienie z banku: sprawdź kwotę i zatwierdź. Kod BLIK jest ważny 2 minuty, więc wysyłaj go od razu po wygenerowaniu. Jeśli coś pójdzie nie tak, bot przyśle zrzut ekranu i możesz wysłać nowy kod albo zapłacić sama.
2. W oknie bota (krok „Płatność”).
3. Na telefonie po zalogowaniu (moje rezerwacje).

**Płatności BLIK przez bota nikt jeszcze nie sprawdził na prawdziwej bramce.** Przy pierwszej rezerwacji miej telefon pod ręką i bądź gotowa zapłacić sama. Bot przypomina co 5 minut. Po 30 minutach sam sprawdza w serwisie, czy jest opłacone, żeby nie zarezerwować drugiego terminu.

## Pliki tworzone przez bota (zostają na Twoim komputerze, nie wysyłaj ich nikomu)

- `profil_przegladarki/`: ciasteczka sesji.
- `historia_terminow.csv`: kiedy terminy się pojawiały i znikały (do analizy).
- `siec_rezerwacji.log`: requesty rezerwacji (zawierają numer PKK).
- `zrzuty/`: zrzuty ekranu z rezerwacji.

## Ważne

- Bot sprawdza co ok. 3,5 minuty. Serwis pozwala na 10 zapytań na godzinę na endpoint, liczone na konto. Szybsze sprawdzanie skończy się blokadą 429 na godzinę.
- Regulamin serwisu zakazuje automatów. Używasz na własne ryzyko.
