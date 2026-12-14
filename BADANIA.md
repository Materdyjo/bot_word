# Research: info-kierowca.pl i konkurencja (stan na grudzień 2026)

Źródła: kod i dokumentacja otwartych projektów, które działają na tym samym serwisie, oraz opisy płatnych aplikacji.

- [losipiuk/examcatch](https://github.com/losipiuk/examcatch): najlepiej udokumentowany. W `specyfikacja.md` (sekcja 6) są pomiary z września 2026, w tym dwie prawdziwe rezerwacje testowe.
- [FilipNowakowicz/info-kierowca-notifier](https://github.com/FilipNowakowicz/info-kierowca-notifier): powiadomienia, automatyczne logowanie przez Profil Zaufany i SMS, opcjonalna autorezerwacja. Forki: dragon791, n1ghtmare13.
- Złap termin ([jak to działa](https://xn--zap-termin-9zb.pl/jak-to-dziala), [regulamin autorezerwacji](https://xn--zap-termin-9zb.pl/autorezerwacja-regulamin)), PrawkoBot ([prawkobot.pl](https://prawkobot.pl/)), mTermin, SzybkiePrawko, PrawkoSniper: płatne usługi działające na serwerach.

## Co się zmieniło od maja i dlaczego stary bot by nie działał

| Problem w starym bocie | Stan faktyczny (wrzesień 2026) | Skutek |
|---|---|---|
| ok. 16 zapytań `OneCenterExam` co 30 s (co 3 dni do przodu) | **Limit 10 zapytań na godzinę na endpoint**, liczony na konto (lub IP), nie na przeglądarkę. Nagłówki `x-ratelimit-limit/remaining/reset`, po przekroczeniu 429. Odpowiedzi 400 też się liczą | Stary bot wyczerpywał limit w pierwszym cyklu, a potem przez godzinę dostawał 429 i nic nie widział |
| odpytywanie co 3 dni | `OneCenterExam` zwraca **wszystkie terminy na ok. 2,5 miesiąca** w jednym wywołaniu | Wystarczy 1 zapytanie na sprawdzenie |
| rezerwacja w nowej karcie (`context.new_page()`) | **Blokada wielu kart** (`tab-guard.js`, `BroadcastChannel`): druga karta pokazuje „Aplikacja jest już otwarta” | Autorezerwacja nie mogła zadziałać |
| ruch myszą co 5 min | Frontend wylogowuje po 10 min bezczynności, a **serwer kończy sesję ok. 60–66 min po zalogowaniu niezależnie od aktywności** (`jwt_refresh_401`). Logowanie ma `ForceAuthn=true`, więc każde wymaga kodu QR | Trzeba logować się mniej więcej co godzinę. Bot musi to wykryć i poprosić o logowanie |
| selektory zgadywane, `sleep(1)` | Selektory zweryfikowane przez examcatch na żywym serwisie. Po zaznaczeniu godziny otwiera się okno „Potwierdź wybrany egzamin” | Stary flow zatrzymałby się na tym oknie |
| „Data rozpoczęcia” = dzień przed terminem | Najwcześniejsza data to dziś + 2 dni, wcześniejszą serwis może odrzucić | Lepiej wpisać dzień egzaminu albo nic nie zmieniać |
| WORD wybierany ręcznie | **Rezerwacja działa tylko w WORD, w którym jest PKK**. Inny ośrodek kończy się błędem „PKK znajduje się w WORD innym niż podany w rezerwacji” | Jej `ORGANIZATION_ID` musi być ośrodkiem jej PKK |
| stała data `2026-05-06` w kodzie | – | Usunięte |

## API (wywoływane z wnętrza zalogowanej strony)

| Cel | Wywołanie |
|---|---|
| wszystkie terminy w 1 WORD | `POST /bknd/exam/api/v1/Schedules/user/OneCenterExam`, `organizationId` = lista z **dokładnie 1** id |
| najbliższy termin w 5 WORD | `POST /bknd/exam/api/v1/Schedules/user/MultipleCentersExams`, **dokładnie 5** id (resztę dopełnić innymi i odrzucić), zasięg ok. 28 dni |
| profile PKK | `GET /bknd/status/api/v1/pkk/get_profiles_for_reservation` |
| słownik WORD (91 ośrodków) | `GET /bknd/config/api/v1/dict/words` |
| utworzenie / potwierdzenie rezerwacji | `POST /bknd/exam/api/v1/Reservations/create`, potem SSE `/Reservations/confirm/{id}` |
| moje rezerwacje | `GET /bknd/exam/api/v1/Reservations` (statusy: `PlaceReserved`, `PaymentRequested`, `PaymentConfirmed`, `SignupConfirmed`, `Cancelled`...) |

Body zapytań o terminy: `{startDate, organizationId: [..], category, profileNumber, profileType: "Pkk"}`.

Brak WAF i CAPTCHA. Sesja to ciasteczka `__Secure-PUDOJT*`. Nagłówki XSRF nie są potrzebne.

**Kody kategorii:** examcatch wyprowadza je z enuma we frontendzie (`AM=0, A1=1, A2=2, A=3, B1=4, B=5, ...`). Lista w notifierze podaje inne numery (`A=1, ..., B=5`). Obie zgadzają się tylko dla B, więc bot bierze kategorię z profilu PKK.

**Body `Reservations/create` nadal nie jest publicznie znane.** Nikt go nie opublikował: wszystkie projekty klikają ostatni przycisk w UI. Bot zapisuje teraz ten request do `siec_rezerwacji.log`, więc po pierwszej prawdziwej rezerwacji będziemy go mieli.

## Jak to robi konkurencja

- **examcatch:** dwa endpointy na zmianę (osobne limity), co 210 s (ok. 17 zapytań/h). Zostawia 2 zapytania `OneCenterExam` na formularz. Po przegranej rezerwacji planuje dodatkowe sprawdzenia na moment, gdy cudza nieopłacona rezerwacja wygaśnie (po 30 min). Kod logowania wysyła mailem i WhatsAppem. Formularz klika bez stałych pauz.
- **info-kierowca-notifier:** sprawdza domyślnie co 7 min, z twardym limitem 10/h. Ma automatyczny relogin przez Profil Zaufany: login i hasło są w systemowym sejfie, a kod SMS czyta z Google Messages Web. Dzięki temu nikt nie musi skanować QR co godzinę (działa tylko z Androidem). Autorezerwacja jest eksperymentalna i domyślnie wyłączona.
- **Płatne usługi (Złap termin, PrawkoBot):** działają na swoich serwerach. Złap termin loguje przez WebView i według [prawko.plus](https://www.prawko.plus/szybszy-egzamin-nie-za-cene-bezpieczenstwa/) wysyła sesję na swój serwer. Ich przewaga to skala: limit jest liczony na konto, więc wielu klientów obserwujących ten sam WORD daje im łącznie wiele sprawdzeń na godzinę. Gdy jedno konto zobaczy termin, rezerwują go sesją tego klienta, który ma pasujące kryteria. Jedno konto nie dorówna im częstotliwością, możemy wygrać tylko na szybkości reakcji i sprytnym rozłożeniu sprawdzeń.

## Co zmieniłem w bocie (word_bot.py v2)

1. **Limit zapytań:** zapytanie co ok. 200 s, na zmianę `OneCenterExam` i `MultipleCentersExams`. Bot czyta `x-ratelimit-*` i nigdy nie schodzi do zera (zapas na formularz). Po 429 czeka na reset.
2. **Jedna karta:** rezerwacja w tej samej karcie, sekwencyjnie (bez równoległego `create_task`).
3. **Formularz według zweryfikowanych selektorów:** krok 1 (PKK, profil, tryb „wybierz ośrodek”, WORD), krok 2 (egzamin praktyczny, panel dnia, wiersz godziny, okno „Potwierdź i przejdź dalej”), krok 3 (Polski), krok 4 (podsumowanie), krok 5 (czeka na „Rezerwacja została potwierdzona” albo komunikat błędu). Bez stałych pauz: na atrapie serwisu cały przebieg trwa ok. 2,5 s.
4. **Tryb próby** `--proba`: przechodzi formularz do podsumowania, a requesty tworzące rezerwację są zablokowane w przeglądarce. Pozwala sprawdzić selektory na prawdziwym serwisie bez ryzyka.
5. **Wykrywanie „zniknięć”:** gdy pilny termin znika z harmonogramu, ktoś go właśnie zarezerwował. Jeśli nie zapłaci, termin wróci po 30 min, więc bot planuje dodatkowe sprawdzenia w oknie `[ostatnio widziany + 30 min, zniknięcie + 30 min]` (plus 1 min zapasu). Examcatch robi to tylko po własnej przegranej, my po każdym zniknięciu pilnego terminu. To nasza główna przewaga przy tym samym limicie.
6. **Sesja:** keep-alive co 60 s przez zdarzenie `mousemove` w stronie (działa przy wyłączonym ekranie). Bot klika też okno „brak aktywności”. Przy wylogowaniu sam przechodzi do logowania mObywatelem i wysyła na **Telegram zdjęcie kodu QR i kod tekstowy** („Wpisz kod” w mObywatelu, więc da się zalogować z tego samego telefonu).
7. **Po rezerwacji:** przypomnienia o płatności co 5 min. Po 30 min bot sprawdza status w `GET /Reservations`, żeby nie zarezerwować drugiego terminu, gdy płatność przeszła. Na starcie wykrywa istniejącą opłaconą rezerwację i wtedy tylko powiadamia o wcześniejszych terminach.
8. **Komendy Telegram:** `/status`, `/pauza`, `/wznow`, `/zaplacone`, `/szukaj`.
9. **Dane do analizy:** `historia_terminow.csv` (kiedy terminy się pojawiają i znikają) i `siec_rezerwacji.log` (requesty rezerwacji).
10. **Trwały profil przeglądarki** (`profil_przegladarki/`): po restarcie bota sesja czasem przetrwa bez QR.

## Co dalej (kolejność według zysku)

1. **Uruchomić `python word_bot.py --proba`** na prawdziwym koncie. Selektory pochodzą z września, mogły się zmienić.
2. **Po 1–2 tygodniach przeanalizować `historia_terminow.csv`.** Jeśli zwolnienia skupiają się o konkretnych porach (np. rano po otwarciu WORD albo po 30-minutowych wygaśnięciach), można przesunąć budżet 20 zapytań/h na te godziny.
3. **Bezpośredni `Reservations/create`** zamiast klikania (o sekundy szybciej). Wymaga body z `siec_rezerwacji.log` po pierwszej rezerwacji. Bez przetestowania na prawdziwej rezerwacji nie warto tego wdrażać.
4. **„Rozgrzany” formularz:** trzymanie strony na kroku „Termin” z wybranym WORD. Oszczędza ok. 1–2 s na kroku 1, ale wejście w ten krok zużywa zapytanie z limitu.
5. **Profil Zaufany + automatyczny SMS** (jak w notifierze), żeby nie skanować QR co godzinę. Wymaga Androida i trzymania hasła w sejfie systemowym.

## Czy da się nie logować co godzinę?

Serwer kończy sesję ok. 60–66 min po zalogowaniu, niezależnie od aktywności. Każde logowanie ma `ForceAuthn=true`, więc login.gov.pl za każdym razem wymaga pełnego uwierzytelnienia. Ruchem myszy ani odświeżaniem tego się nie obejdzie. Są trzy drogi:

1. **mObywatel + kod z Telegrama** (wdrożone): co godzinę przychodzi kod, w mObywatelu „Wpisz kod”, ok. 20 s. Opcjonalnie cisza nocna (`CISZA_OD`/`CISZA_DO`).
2. **Profil Zaufany + automatyczne SMS** (tak robi info-kierowca-notifier): login i hasło w sejfie systemowym, a kod SMS czytany z Google Messages Web (tylko Android). Logowanie jest wtedy w pełni automatyczne. **Nie wdrożyłem tego**, bo bot dostaje stały dostęp do Profilu Zaufanego, a on służy też do podpisywania pism i spraw urzędowych. Do tego automatycznie przepuszcza drugi składnik (SMS), który ma potwierdzać obecność człowieka. Jeśli ktoś zdobędzie komputer, zdobywa tożsamość. Do decyzji właścicielki konta.
3. **Płatne usługi** trzymają sesję na swoim serwerze, ale też muszą co godzinę przelogować klienta.

## Płatność BLIK przez Telegram (wdrożone, nieprzetestowane na prawdziwej bramce)

Nie wiadomo publicznie, jakiego operatora płatności używa info-kierowca.pl. Dlatego bot szuka elementów ogólnie: klika przyciski w rodzaju „Przejdź do płatności”/„Zapłać”, wybiera kafelek BLIK i szuka pola na 6 cyfr (także w iframe i w wariancie 6 osobnych pól). Następnie wpisuje kod, wysyła formularz i przysyła zrzut ekranu. Kwotę zatwierdza człowiek w aplikacji banku, więc bot nie wyda pieniędzy bez tego potwierdzenia. Przy pierwszej prawdziwej płatności trzeba patrzeć na zrzuty i ewentualnie poprawić selektory.

## Strategia: gdzie da się wygrać z botami konkurencji

O zwolniony termin decyduje suma trzech czasów: **wykrycie + reakcja + przestoje bez sesji**.

| Czas | My | Płatne usługi | Co robimy |
|---|---|---|---|
| Wykrycie losowego zwolnienia | średnio ok. 1,7 min (ok. 18 sprawdzeń/h) | sekundy: wiele kont klientów w tym samym WORD daje łącznie setki sprawdzeń/h | Tu nie wygramy. Częstsze pytanie skończy się 429 albo blokadą konta |
| Wykrycie terminu wracającego po 30 min (nieopłacona rezerwacja) | **co do minuty**: wiemy, kiedy wróci | zależy od ich częstotliwości | Zrobione: zniknięcie widzimy na obu endpointach, a dodatkowe sprawdzenia trafiają w okno ok. 1–2 min |
| Reakcja | klikanie formularza (na atrapie 2,5 s, na żywo pewnie 5–10 s) | nieznana | Następny krok: rezerwacja jednym requestem (`--analiza`, potem < 1 s) |
| Przestoje bez sesji | czas od wygaśnięcia do zalogowania | to samo, też godzinne sesje | Zrobione: ostrzeżenie 5 min przed końcem sesji, kod QR od razu na Telegram, licznik przestojów w `/status` |

Wnioski:

- **Najwięcej da szybkie przelogowanie.** Każde 10 min bez sesji to 10 min, w których bot jest ślepy.
- **Terminy wracające po 30 min to nasza nisza.** Płatne aplikacje rezerwują automatycznie dla wielu osób i część z nich nie płaci w terminie. Wtedy termin wraca do puli w przewidywalnym momencie.
- **Przesuwanie zapytań między godzinami nic nie daje.** Limit odnawia się co godzinę, a niewykorzystane zapytania przepadają. Pomogłoby tylko rozłożenie ich wewnątrz godziny, czyli to, co już robimy przy terminach wracających po 30 min.
- **Szersze kryteria to większa szansa.** Godziny `GODZINA_OD`/`GODZINA_DO` i dalszy `termin_graniczny()` dają więcej pasujących terminów.
- **Poza botem:** jeśli w pobliskim WORD kolejki są wyraźnie krótsze, przeniesienie profilu PKK do innego ośrodka może dać więcej niż jakakolwiek optymalizacja. Formalności trzeba sprawdzić w starostwie albo WORD.
- **Czego nie robimy:** odpytywania ponad limit, wielu kont ani sesji do obchodzenia limitu, szukania kolejnych endpointów z osobnymi limitami. Zysk byłby niewielki, a ryzyko blokady konta duże.

## Ryzyka

- Regulamin zakazuje automatów, a konto jest powiązane z tożsamością (mObywatel). Bot trzyma się limitów serwisu i nie używa wielu sesji ani kont do ich obchodzenia.
- API jest nieudokumentowane i może się zmienić z dnia na dzień.
- Zmiana lub anulowanie terminu jest możliwe najpóźniej 2 dni robocze przed egzaminem.
