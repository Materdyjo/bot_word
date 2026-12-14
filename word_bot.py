"""
WORD Bot v2: łapie zwolnione terminy egzaminu praktycznego na info-kierowca.pl.

Co robi:
  * sprawdza terminy z wnętrza zalogowanej przeglądarki, w granicach limitu serwisu
    (10 zapytań/h na endpoint, dwa endpointy na zmianę),
  * pisze na Telegram o nowych terminach,
  * sam przeklikuje rezerwację do kroku „Potwierdzenie” (termin trzymany 30 min), płatność robisz Ty,
  * gdy sesja wygaśnie (serwis kończy ją ok. godzinę po zalogowaniu), wysyła na Telegram kod QR
    i kod tekstowy do zalogowania w mObywatelu.

Uruchomienie:      python word_bot.py
Próba formularza:  python word_bot.py --proba   (przechodzi formularz do podsumowania, NIC nie rezerwuje)

Szczegóły i wyniki researchu: README.md i BADANIA.md.
"""

import asyncio
import base64
import csv
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from playwright.async_api import Error as PWError
from playwright.async_api import TimeoutError as PWTimeout
from playwright.async_api import async_playwright

# ============================================================
# KONFIGURACJA
# ============================================================
# Token i chat ID możesz też podać w zmiennych środowiskowych WORD_BOT_TOKEN i WORD_BOT_CHAT_ID.
TELEGRAM_TOKEN = os.environ.get("WORD_BOT_TOKEN", "WKLEJ_SWOJ_TOKEN")
CHAT_ID = os.environ.get("WORD_BOT_CHAT_ID", "WKLEJ_SWOJE_CHAT_ID")

# Ośrodek WORD. Musi to być WORD, w którym jest Twój profil PKK: serwis odrzuca rezerwację w innym.
# 60 = WORD Szczecin. Ustaw None, a bot po zalogowaniu wypisze listę ośrodków i zapyta o numer.
ORGANIZATION_ID = 60

# Kategoria. None = weź z profilu PKK (zalecane). Kat. B = 5.
CATEGORY = None

# Czy bot ma sam rezerwować pasujący termin (True) czy tylko powiadamiać (False).
AUTO_REZERWACJA = True

# Dopuszczalne godziny rozpoczęcia egzaminu.
GODZINA_OD = "00:00"
GODZINA_DO = "23:59"

# Płatność BLIK przez Telegram: po rezerwacji wyślij botowi sam 6-cyfrowy kod BLIK (albo „/blik 123456”).
# Bot przejdzie do płatności, wpisze kod, a Ty potwierdzasz kwotę w aplikacji banku. False = płacisz sama.
PLATNOSC_BLIK = True

# Cisza nocna dla logowania: gdy sesja wygaśnie w tych godzinach, bot nie wysyła kodów QR do rana
# (i w tym czasie nie sprawdza terminów). None = bez ciszy. Przykład: CISZA_OD = "23:00", CISZA_DO = "07:00".
CISZA_OD = None
CISZA_DO = None

# Nie rezerwuj egzaminu, który zaczyna się za mniej niż tyle godzin.
MIN_GODZIN_DO_EGZAMINU = 0

# Ile dni do przodu logować terminy (powiadomienia w konsoli i w historia_terminow.csv).
MONITOR_DAYS = 45


def termin_graniczny():
    """Do kiedy termin jest „pilny”: wtedy bot go rezerwuje i pisze na Telegram. Domyślnie koniec przyszłego tygodnia."""
    today = datetime.now().date()
    return today + timedelta(days=(6 - today.weekday()) % 7 + 7)


# Co ile sekund sprawdzać (na zmianę dwoma endpointami). 200 s ≈ 18 zapytań/h, czyli tuż pod limitem 2 × 10/h.
# Szybciej nie ma sensu: serwis i tak odda 429, a bot będzie czekał na reset limitu.
INTERWAL_S = 200
# Ile zapytań zostawić w zapasie. Formularz rezerwacji sam wywołuje OneCenterExam (wejście w krok „Termin”).
REZERWA_ONE_CENTER = 2
REZERWA_MULTI = 1
# ============================================================

BASE = "https://info-kierowca.pl"
ONE_CENTER = "/bknd/exam/api/v1/Schedules/user/OneCenterExam"
MULTI_CENTER = "/bknd/exam/api/v1/Schedules/user/MultipleCentersExams"
RESERVATIONS = "/bknd/exam/api/v1/Reservations"
PKK_PROFILES = "/bknd/status/api/v1/pkk/get_profiles_for_reservation"
WORDS = "/bknd/config/api/v1/dict/words"

# Kolejność enuma kategorii we frontendzie; indeks = kod wysyłany do API (B = 5).
CATEGORY_CODES = ("AM", "A1", "A2", "A", "B1", "B", "C1", "C", "D1", "D",
                  "B+E", "C1+E", "C+E", "D1+E", "D+E", "T", "PT")
# MultipleCentersExams wymaga dokładnie 5 ośrodków; dopełniamy listę innymi i odrzucamy ich wyniki.
FILLER_CENTERS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10)

HOLD_MINUTES = 30  # tyle serwis trzyma nieopłaconą rezerwację
PAID_STATUSES = {"PaymentConfirmed", "SignupRequest", "SignupConfirmed"}
HELD_STATUSES = {"PlaceReserved", "PaymentRequested"}

# Teksty i selektory formularza (zweryfikowane na żywym serwisie we wrześniu 2026, patrz BADANIA.md).
NEXT_BUTTON = "Zapisz i przejdź dalej"
PKK_LABEL = "PKK - Profil kandydata na kierowcę (PKK)"
SINGLE_CENTER_MODE = "Wybierz ośrodek WORD i pokaż wszystkie terminy egzaminów"
PRACTICAL_LABEL = re.compile(r"^\s*Egzamin praktyczny\s*$")
POLISH_LABEL = re.compile(r"^\s*(język\s+)?polski\s*$", re.IGNORECASE)
SLOT_CONFIRM_BUTTON = "Potwierdź i przejdź dalej"
CONFIRMED_TEXT = "Rezerwacja została potwierdzona"
WRONG_CENTER_TEXT = "innym niż podany w rezerwacji"
SESSION_WARNING_BUTTON = "app-session-timeout-warning-dialog .session-timeout-warning__actions button"
ALERT_SELECTOR = "app-general-alert-dialog:visible, mat-snack-bar-container:visible"
T = 15_000  # ms, czas na pojawienie się elementu

MOBYWATEL_HOST = "login.mobywatel.gov.pl"
QR_API = "/api/login/auth/qr-code"
MAX_LOGIN_CODES = 12

DATA_DIR = Path(__file__).resolve().parent
PROFILE_DIR = DATA_DIR / "profil_przegladarki"
HISTORY_CSV = DATA_DIR / "historia_terminow.csv"
NETWORK_LOG = DATA_DIR / "siec_rezerwacji.log"
SCREENSHOTS = DATA_DIR / "zrzuty"

FETCH_JS = """async ({path, method, body}) => {
  const headers = {Accept: 'application/json'};
  if (body !== null) headers['Content-Type'] = 'application/json';
  const r = await fetch(path, {method, headers, body: body === null ? undefined : JSON.stringify(body)});
  const h = {};
  r.headers.forEach((v, k) => { h[k] = v; });
  return {status: r.status, headers: h, text: await r.text()};
}"""


def now():
    return datetime.now().strftime("%H:%M:%S")


def in_quiet_hours():
    if not CISZA_OD or not CISZA_DO:
        return False
    t = datetime.now().strftime("%H:%M")
    return CISZA_OD <= t < CISZA_DO if CISZA_OD < CISZA_DO else (t >= CISZA_OD or t < CISZA_DO)


def log(msg):
    print(f"[{now()}] {msg}", flush=True)


# ------------------------------------------------------------ Telegram

class Telegram:
    def __init__(self, token, chat_id):
        self.token = token
        self.chat_id = str(chat_id)
        self.enabled = not token.startswith("WKLEJ") and not self.chat_id.startswith("WKLEJ")
        self.offset = None

    def _call(self, method, data=None, content_type="application/json", timeout=10):
        url = f"https://api.telegram.org/bot{self.token}/{method}"
        req = urllib.request.Request(url, data=data, headers={"Content-Type": content_type} if data else {})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())

    def _send(self, text):
        if not self.enabled:
            return
        try:
            body = json.dumps({"chat_id": self.chat_id, "text": text, "parse_mode": "HTML",
                               "disable_web_page_preview": True}).encode()
            self._call("sendMessage", body)
        except Exception as e:
            log(f"❌ Błąd Telegram: {e}")

    def _send_photo(self, png, caption):
        if not self.enabled:
            return
        boundary = uuid.uuid4().hex
        parts = []
        for name, value in (("chat_id", self.chat_id), ("caption", caption), ("parse_mode", "HTML")):
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="qr.png"\r\n'
                     f'Content-Type: image/png\r\n\r\n'.encode() + png + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        try:
            self._call("sendPhoto", b"".join(parts), f"multipart/form-data; boundary={boundary}", timeout=20)
        except Exception as e:
            log(f"❌ Błąd Telegram (zdjęcie): {e}")
            self._send(caption)

    def _commands(self):
        """Nowe wiadomości z czatu (komendy typu /status). Przy pierwszym wywołaniu pomija stare."""
        if not self.enabled:
            return []
        params = {"timeout": 0}
        if self.offset is not None:
            params["offset"] = self.offset
        try:
            data = self._call("getUpdates?" + urllib.parse.urlencode(params))
        except Exception:
            return []
        updates = data.get("result", [])
        first_call = self.offset is None
        if updates:
            self.offset = updates[-1]["update_id"] + 1
        elif first_call:
            self.offset = 0
        if first_call:
            return []
        texts = []
        for u in updates:
            msg = u.get("message") or {}
            if str((msg.get("chat") or {}).get("id")) == self.chat_id and msg.get("text"):
                texts.append(msg["text"].strip().lower())
        return texts

    async def send(self, text):
        await asyncio.to_thread(self._send, text)

    async def send_photo(self, png, caption):
        await asyncio.to_thread(self._send_photo, png, caption)

    async def commands(self):
        return await asyncio.to_thread(self._commands)


# ------------------------------------------------------------ API serwisu

class SessionExpired(Exception):
    pass


class RateLimited(Exception):
    pass


class AwayFromService(Exception):
    """Karta jest poza info-kierowca.pl (np. bramka płatności albo login.gov.pl)."""


class ApiError(Exception):
    def __init__(self, msg, status=None):
        super().__init__(msg)
        self.status = status


class Budget:
    """Limit zapytań jednego endpointu (okno stałe, 10/h). Liczone z nagłówków x-ratelimit-*."""

    def __init__(self):
        self.limit = 10
        self.remaining = None
        self.reset_at = None  # epoch s
        self.sent = []  # czasy naszych zapytań, gdy serwis nie podał nagłówków

    def update(self, headers):
        h = {k.lower(): v for k, v in headers.items()}
        try:
            if "x-ratelimit-limit" in h:
                self.limit = int(h["x-ratelimit-limit"])
            if "x-ratelimit-remaining" in h:
                self.remaining = int(h["x-ratelimit-remaining"])
            if "x-ratelimit-reset" in h:
                r = float(h["x-ratelimit-reset"])
                self.reset_at = r if r > 1e9 else time.time() + r
        except ValueError:
            pass

    def left(self):
        t = time.time()
        if self.reset_at and t >= self.reset_at:
            return self.limit
        if self.remaining is not None:
            return self.remaining
        self.sent = [s for s in self.sent if t - s < 3600]
        return self.limit - len(self.sent)

    def can_spend(self, reserve):
        return self.left() > reserve

    def wait_seconds(self):
        if self.reset_at:
            return max(0, self.reset_at - time.time())
        if self.sent:
            return max(0, self.sent[0] + 3600 - time.time())
        return 60


class Api:
    def __init__(self, page):
        self.page = page
        self.budgets = {ONE_CENTER: Budget(), MULTI_CENTER: Budget()}

    async def request(self, method, path, body=None):
        url = self.page.url
        if url.startswith(BASE) and "/login" in url:
            raise SessionExpired("strona logowania")
        if not url.startswith(BASE):
            raise AwayFromService(url)
        try:
            r = await self.page.evaluate(FETCH_JS, {"path": path, "method": method, "body": body})
        except PWError as e:
            raise ApiError(f"fetch nie powiódł się: {str(e).splitlines()[0]}")
        status = int(r["status"])
        budget = self.budgets.get(path)
        if budget:
            budget.sent.append(time.time())
            budget.update(r["headers"])
        try:
            data = json.loads(r["text"]) if r["text"] else None
        except json.JSONDecodeError:
            data = r["text"]
        if status in (401, 403):
            raise SessionExpired(f"{path}: HTTP {status}")
        if status == 429:
            if budget:
                budget.remaining = 0
            raise RateLimited(f"{path}: limit zapytań przekroczony")
        if status >= 400:
            raise ApiError(f"{path}: HTTP {status} {str(data)[:300]}", status)
        return data


@dataclass(frozen=True)
class Slot:
    id: str
    dt: datetime
    places: int

    def fmt(self):
        return self.dt.strftime("%d.%m.%Y %H:%M")


def parse_entries(entries, org_id):
    out = []
    for e in entries or []:
        if e.get("examType") != "Practice" or not e.get("practiceDateTime"):
            continue
        if int(e.get("placePracticeAmount") or 0) <= 0:
            continue
        if e.get("organizationId") not in (None, org_id):
            continue
        out.append(Slot(str(e.get("practiceId")), datetime.fromisoformat(e["practiceDateTime"]),
                        int(e["placePracticeAmount"])))
    return out


# ------------------------------------------------------------ Bot

class Bot:
    def __init__(self, page, tg, dry_run=False):
        self.page = page
        self.tg = tg
        self.api = Api(page)
        self.dry_run = dry_run
        self.org_id = ORGANIZATION_ID
        self.center_name = None
        self.category = CATEGORY
        self.profile = None  # {"profileNumber":..., "profileType":...}
        self.start_offset_days = 2  # najwcześniejszy startDate akceptowany przez serwis

        self.snapshot = {}  # id -> Slot z ostatniego pełnego harmonogramu
        self.snapshot_at = None
        self.seen = set()
        self.notified = set()
        self.attempted = {}  # id -> czas nieudanej próby
        self.planned = []  # czasy dodatkowych sprawdzeń (epoch)
        self.next_check = 0.0
        self.next_endpoint = ONE_CENTER

        self.mode = "szukam"  # szukam | platnosc | oplacone
        self.held = None  # Slot zarezerwowany i czekający na płatność / opłacony
        self.held_until = None
        self.last_reminder = 0.0
        self.paused = False
        self.auto = AUTO_REZERWACJA
        self.last_keepalive = 0.0
        self.checks = 0
        self.last_seen = {}  # id -> kiedy ostatnio widzieliśmy termin (dowolnym endpointem)
        self.vanished = set()  # terminy, dla których już zaplanowano sprawdzenia po zniknięciu
        self.prev_nearest = None  # najbliższy termin z poprzedniego zapytania MultipleCentersExams
        self.logged_in_at = time.time()
        self.warned_expiry = False
        self.downtime_s = 0.0
        self.qr_response = None
        page.on("response", self._on_response)
        page.on("request", self._on_request)

    # ---------- sieć (log rezerwacji: po pierwszej prawdziwej rezerwacji poznamy body Reservations/create)

    def _on_response(self, resp):
        if QR_API in resp.url and resp.ok:
            self.qr_response = resp
        if "/Reservations/" in resp.url:
            self._netlog(f"<- {resp.status} {resp.url}")

    def _on_request(self, req):
        if "/Reservations/" in req.url or "/payments/" in req.url:
            self._netlog(f"-> {req.method} {req.url} {req.post_data or ''}")

    @staticmethod
    def _netlog(line):
        try:
            with open(NETWORK_LOG, "a", encoding="utf-8") as f:
                f.write(f"{datetime.now().isoformat(timespec='seconds')} {line}\n")
        except OSError:
            pass

    @staticmethod
    def history(event, slot):
        try:
            new = not HISTORY_CSV.exists()
            with open(HISTORY_CSV, "a", newline="", encoding="utf-8") as f:
                w = csv.writer(f, delimiter=";")
                if new:
                    w.writerow(["czas", "zdarzenie", "termin", "id", "miejsca"])
                w.writerow([datetime.now().isoformat(timespec="seconds"), event, slot.fmt(), slot.id, slot.places])
        except OSError:
            pass

    async def screenshot(self, name):
        try:
            SCREENSHOTS.mkdir(exist_ok=True)
            path = SCREENSHOTS / f"{datetime.now():%Y%m%d-%H%M%S}-{name}.png"
            await self.page.screenshot(path=str(path), full_page=True)
            log(f"📸 Zrzut ekranu: {path}")
        except (PWError, OSError):
            pass

    # ---------- sesja i logowanie

    def logged_in_url(self):
        url = self.page.url
        return url.startswith(BASE) and "/login" not in url

    async def keep_alive(self):
        if time.time() - self.last_keepalive < 60 or not self.logged_in_url():
            return
        self.last_keepalive = time.time()
        try:
            warn = self.page.locator(SESSION_WARNING_BUTTON)
            if await warn.count() and await warn.first.is_visible():
                await warn.first.click()
                log("🖱️  Potwierdzono okno „brak aktywności”")
            # Frontend liczy bezczynność z zdarzeń na window; to działa też przy wyłączonym ekranie.
            await self.page.evaluate("() => window.dispatchEvent(new MouseEvent('mousemove'))")
        except PWError:
            pass

    async def ensure_logged_in(self, reason=None):
        if self.logged_in_url() and reason is None:
            return
        if reason:
            log(f"🔒 Sesja wygasła ({reason})")
        await self.login()

    async def login(self):
        """Logowanie przez mObywatel. Kod QR i kod tekstowy idą na Telegram, możesz też zeskanować z ekranu."""
        page = self.page
        down_since = time.time()
        if in_quiet_hours() and not self.logged_in_url():
            log(f"🌙 Sesja wygasła w ciszy nocnej, czekam do {CISZA_DO} (możesz zalogować się ręcznie w oknie bota)")
            while in_quiet_hours() and not self.logged_in_url():
                await asyncio.sleep(30)
            if self.logged_in_url():
                return
        await self.tg.send("🔒 <b>Trzeba się zalogować do info-kierowca.pl</b>\nZaraz wyślę kod QR.")
        codes = 0
        while True:
            try:
                await page.goto(f"{BASE}/login", wait_until="load")
                await page.wait_for_timeout(2000)
                if self.logged_in_url():
                    break
                try:
                    await page.get_by_text("ODRZUĆ WSZYSTKIE").first.click(timeout=3000)
                except PWError:
                    pass
                self.qr_response = None
                try:
                    await page.get_by_text("login.gov.pl").first.click(no_wait_after=True, timeout=T)
                except PWTimeout:
                    pass
                await page.wait_for_url(lambda u: "login.gov.pl" in u or MOBYWATEL_HOST in u
                                        or (u.startswith(BASE) and "/login" not in u), timeout=60_000)
                if self.logged_in_url():
                    break
                if MOBYWATEL_HOST not in page.url:
                    name = re.compile("Aplikacja mObywatel")
                    option = page.get_by_role("link", name=name).or_(page.get_by_role("button", name=name))
                    await option.first.click(no_wait_after=True, timeout=T)
                    await page.wait_for_url(lambda u: MOBYWATEL_HOST in u or u.startswith(BASE), timeout=60_000)
                # Czekamy na kolejne kody QR; po 5 min kod wygasa i klikamy „Odśwież kod QR”.
                while not self.logged_in_url():
                    for _ in range(60):
                        if self.qr_response:
                            break
                        await page.wait_for_timeout(250)
                    code = await self._take_qr()
                    if code and codes < MAX_LOGIN_CODES:
                        codes += 1
                        png, text, valid_until = code
                        caption = (f"🔑 <b>Zaloguj bota w mObywatelu</b> (kod ważny do {valid_until:%H:%M})\n"
                                   f"• Na innym telefonie/ekranie: mObywatel → Kod QR → Zeskanuj kod QR\n"
                                   f"• Na tym samym telefonie: skopiuj kod poniżej, mObywatel → Kod QR → "
                                   f"Zeskanuj kod QR → Wpisz kod → Dalej → Udostępnij dane\n\n<code>{text}</code>")
                        if png:
                            await self.tg.send_photo(png, caption)
                        else:
                            await self.tg.send(caption)
                    try:
                        wait_ms = max(10_000, (valid_until - datetime.now()).total_seconds() * 1000 + 5000) if code else 300_000
                        await page.wait_for_url(lambda u: u.startswith(BASE) and "/login" not in u, timeout=wait_ms)
                        break
                    except PWTimeout:
                        pass
                    refresh = page.locator("button, [role=button], [role=link]").filter(has_text="Odśwież kod QR")
                    try:
                        await refresh.first.click(timeout=30_000)
                        log("🔄 Kod QR wygasł, pobieram nowy")
                    except PWError:
                        break  # strona nie dała nowego kodu: zaczynamy logowanie od nowa
                if self.logged_in_url():
                    break
            except PWError as e:
                log(f"⚠️  Automatyczne logowanie nie wyszło ({str(e).splitlines()[0]}). Zaloguj się ręcznie w oknie bota.")
                await self.tg.send("⚠️ Nie udało się otworzyć logowania automatycznie. Zaloguj się ręcznie w oknie bota.")
                await self.screenshot("logowanie")
                while not self.logged_in_url():
                    await asyncio.sleep(2)
                break
        await page.wait_for_timeout(2000)
        self.downtime_s += time.time() - down_since
        self.logged_in_at, self.warned_expiry = time.time(), False
        log(f"✅ Zalogowano (przerwa: {int((time.time() - down_since) // 60)} min)")
        await self.tg.send("✅ Zalogowano. Serwis kończy sesję po ok. godzinie, wtedy wyślę nowy kod.")

    async def _take_qr(self):
        resp, self.qr_response = self.qr_response, None
        if resp is None:
            return None
        try:
            data = await resp.json()
        except Exception:
            return None
        token = str(data.get("token") or "")
        if not token:
            return None
        png = None
        value = data.get("value") or ""
        if value.startswith("data:image/png;base64,"):
            try:
                png = base64.b64decode(value.split(",", 1)[1])
            except ValueError:
                png = None
        epochs = [int(p) for p in token.split(";") if re.fullmatch(r"\d{10}", p)]
        validity = epochs[1] - epochs[0] if len(epochs) >= 2 and epochs[1] > epochs[0] else 300
        return png, token, datetime.now() + timedelta(seconds=validity)

    async def call(self, method, path, body=None):
        """Zapytanie API; gdy sesja wygasła, loguje ponownie i powtarza raz."""
        try:
            return await self.api.request(method, path, body)
        except SessionExpired as e:
            await self.ensure_logged_in(str(e))
            return await self.api.request(method, path, body)

    # ---------- start

    async def setup(self):
        await self.ensure_logged_in()
        words = await self.call("GET", WORDS) or []
        names = {w.get("id"): w.get("name") for w in words if isinstance(w, dict)}
        if self.org_id is None:
            print("\nOśrodki WORD (id  nazwa):")
            for wid, name in sorted(names.items(), key=lambda x: str(x[1])):
                print(f"  {wid:>6}  {name}")
            self.org_id = int(input("\nPodaj id ośrodka, w którym jest Twój PKK (wpisz też w ORGANIZATION_ID): ").strip())
        self.center_name = (names.get(self.org_id) or "").strip()
        if not self.center_name:
            raise SystemExit(f"Nie znam ośrodka o id {self.org_id}. Ustaw ORGANIZATION_ID = None, żeby zobaczyć listę.")

        profiles = await self.call("GET", PKK_PROFILES) or []
        if profiles:
            p = profiles[0]
            if len(profiles) > 1:
                log(f"⚠️  Masz {len(profiles)} profile PKK, biorę pierwszy ({p.get('categoryName')}).")
            self.profile = {"profileNumber": str(p.get("pkkNumber")), "profileType": "Pkk"}
            if self.category is None:
                cat = str(p.get("categoryName") or "").upper()
                if cat in CATEGORY_CODES:
                    self.category = CATEGORY_CODES.index(cat)
        if self.category is None:
            self.category = 5
            log("⚠️  Nie odczytałem kategorii z profilu, przyjmuję B (5).")
        log(f"Ośrodek: {self.center_name} ({self.org_id}), kategoria: {CATEGORY_CODES[self.category]}")

        # Masz już opłacony egzamin? Wtedy tylko powiadamiamy o wcześniejszych terminach.
        try:
            for r in await self.call("GET", RESERVATIONS) or []:
                if r.get("status") in PAID_STATUSES | HELD_STATUSES and r.get("organizationId") == self.org_id:
                    dt = datetime.fromisoformat(f"{r['practiceExamDate']}T{str(r['practiceExamTime'])[:5]}")
                    if dt > datetime.now() and (self.held is None or dt < self.held.dt):
                        self.held = Slot(str(r.get("id")), dt, 1)
            if self.held:
                self.mode = "oplacone"
                log(f"📌 Masz już rezerwację na {self.held.fmt()}: szukam tylko wcześniejszych, bez autorezerwacji.")
        except (ApiError, KeyError, ValueError) as e:
            log(f"Nie odczytałem listy rezerwacji: {e}")

    # ---------- sprawdzanie terminów

    def body(self, centers):
        start = date.today() + timedelta(days=self.start_offset_days)
        b = {"startDate": start.isoformat(), "organizationId": centers, "category": self.category}
        if self.profile:
            b.update(self.profile)
        return b

    async def fetch(self, endpoint):
        if endpoint == ONE_CENTER:
            data = await self.call("POST", ONE_CENTER, self.body([self.org_id]))
            days = data.get("examCollectionForDay", []) if isinstance(data, dict) else []
            return [s for d in days for s in parse_entries(d.get("examCollections"), self.org_id)]
        centers = [self.org_id] + [c for c in FILLER_CENTERS if c != self.org_id][:4]
        data = await self.call("POST", MULTI_CENTER, self.body(centers))
        for center in data or []:
            if center.get("wordId") == self.org_id:
                return [s for d in center.get("examCollectionForDay") or []
                        for s in parse_entries(d.get("examCollections") if "examCollections" in d else [d], self.org_id)]
        return []

    def pick_endpoint(self, urgent):
        """Na zmianę oba endpointy (osobne limity). Dodatkowe sprawdzenia wolą pełny harmonogram."""
        order = [ONE_CENTER, MULTI_CENTER] if (urgent or self.next_endpoint == ONE_CENTER) else [MULTI_CENTER, ONE_CENTER]
        for ep in order:
            if self.api.budgets[ep].can_spend(REZERWA_ONE_CENTER if ep == ONE_CENTER else REZERWA_MULTI):
                return ep
        return None

    def fits(self, s):
        t = s.dt.strftime("%H:%M")
        return (s.dt.date() <= termin_graniczny()
                and GODZINA_OD <= t <= GODZINA_DO
                and s.dt >= datetime.now() + timedelta(hours=MIN_GODZIN_DO_EGZAMINU))

    def on_vanished(self, s, t):
        if s.id in self.vanished:
            return
        self.vanished.add(s.id)
        self.history("zniknal", s)
        if self.fits(s) and self.mode != "oplacone":
            log(f"👻 Zniknął {s.fmt()} (ktoś zarezerwował). Może wrócić za 30 min, jeśli nie zapłaci.")
            self.plan_checks(self.last_seen.get(s.id, self.snapshot_at), t)

    def plan_checks(self, last_seen, lost_at):
        """Cudza nieopłacona rezerwacja wraca do puli po 30 min. Sprawdzamy w oknie, w którym może wrócić."""
        lo = (last_seen or lost_at) + HOLD_MINUTES * 60
        hi = lost_at + HOLD_MINUTES * 60
        times = sorted({lo, (lo + hi) / 2, hi, hi + 60})
        self.planned = sorted(set(self.planned) | set(times))[:8]
        log(f"⏰ Zaplanowano dodatkowe sprawdzenia: {', '.join(datetime.fromtimestamp(t).strftime('%H:%M') for t in times)}")

    async def check(self, urgent=False):
        ep = self.pick_endpoint(urgent)
        if ep is None:
            wait = min(b.wait_seconds() for b in self.api.budgets.values())
            log(f"⏳ Limit zapytań wykorzystany, czekam {int(wait // 60)} min {int(wait % 60)} s")
            self.next_check = time.time() + max(wait, 5) + 2
            return
        self.next_endpoint = MULTI_CENTER if ep == ONE_CENTER else ONE_CENTER
        try:
            slots = await self.fetch(ep)
        except RateLimited as e:
            log(f"⏳ {e}")
            return
        except ApiError as e:
            log(f"❌ {e}")
            if e.status == 400 and self.start_offset_days < 4:
                self.start_offset_days += 1
                log(f"Serwis odrzucił datę początkową, przesuwam ją na dziś + {self.start_offset_days} dni")
            return
        self.checks += 1
        t = time.time()
        horizon = datetime.now() + timedelta(days=MONITOR_DAYS)
        slots = [s for s in slots if s.dt <= horizon]

        min_dt = datetime.combine(date.today() + timedelta(days=self.start_offset_days), datetime.min.time())
        current_ids = {s.id for s in slots}
        if ep == ONE_CENTER:
            for sid, s in self.snapshot.items():
                if sid not in current_ids and s.dt >= min_dt:
                    self.on_vanished(s, t)
            self.snapshot, self.snapshot_at = {s.id: s for s in slots}, t
        else:
            # Najbliższy termin zniknął, a nowy najbliższy jest późniejszy (albo brak): ktoś go zajął.
            # To zawęża okno, w którym jego nieopłacona rezerwacja wygaśnie.
            prev = self.prev_nearest
            if prev and prev.id not in current_ids and prev.dt >= min_dt and all(s.dt >= prev.dt for s in slots):
                self.on_vanished(prev, t)
            self.prev_nearest = min(slots, key=lambda s: s.dt) if slots else None
        for s in slots:
            self.last_seen[s.id] = t
            self.vanished.discard(s.id)

        new = [s for s in slots if s.id not in self.seen]
        for s in new:
            self.seen.add(s.id)
            self.history("pojawil" if self.checks > 1 else "na_starcie", s)
        urgent_slots = sorted((s for s in slots if self.fits(s)), key=lambda s: s.dt)
        b = self.api.budgets
        log(f"#{self.checks} {'pełny' if ep == ONE_CENTER else 'najbliższe'}: {len(slots)} terminów, "
            f"{len(urgent_slots)} do {termin_graniczny():%d.%m}, nowych {len(new)} "
            f"(limit: pełny {b[ONE_CENTER].left()}, najbliższe {b[MULTI_CENTER].left()})")
        for s in new:
            if not self.fits(s):
                log(f"📋 Dalszy termin: {s.fmt()} ({s.places} miejsc)")

        if self.mode == "szukam" and self.auto and not self.paused:
            retry_after = t - 10 * 60
            for s in urgent_slots:
                if self.attempted.get(s.id, 0) < retry_after:
                    await self.reserve(s)
                    return
        # Tylko powiadomienia (bez autorezerwacji albo gdy już coś trzymamy).
        better = [s for s in urgent_slots if s.id not in self.notified and (self.held is None or s.dt < self.held.dt)]
        if self.mode == "oplacone" and self.held:
            better = [s for s in slots if s.dt < self.held.dt and s.id not in self.notified]
        for s in better[:5]:
            self.notified.add(s.id)
            await self.tg.send(f"📅 <b>Wolny termin:</b> {s.fmt()} ({s.places} miejsc)\n👉 {BASE}/reservation")

    # ---------- rezerwacja (jedna karta! serwis blokuje drugą kartę)

    async def reserve(self, slot):
        page = self.page
        started = time.monotonic()
        log(f"🤖 Rezerwuję {slot.fmt()}")
        if not self.dry_run:
            await self.tg.send(f"🤖 <b>Znalazłem termin {slot.fmt()}</b>. Rezerwuję...")
        try:
            await self._step_profile()
            await self._step_slot(slot)
            await self._step_language()
            await page.locator("app-step-summary").wait_for(state="visible", timeout=T)
            if self.dry_run:
                await self.screenshot("proba-podsumowanie")
                log(f"🧪 Próba: doszedłem do podsumowania w {time.monotonic() - started:.1f} s. Nic nie zarezerwowano.")
                return True
            await self._click_next(wait=False)
            await self._wait_confirmed()
        except SessionExpired as e:
            self.attempted[slot.id] = time.time()
            await self.ensure_logged_in(str(e))
            return False
        except Exception as e:
            self.attempted[slot.id] = time.time()
            msg = str(e).splitlines()[0] if str(e) else type(e).__name__
            log(f"❌ Rezerwacja nie wyszła: {msg}")
            await self.screenshot("rezerwacja-blad")
            if WRONG_CENTER_TEXT in msg:
                self.auto = False
                await self.tg.send("⛔ <b>Twój PKK jest w innym WORD niż ustawiony w bocie.</b>\n"
                                   "Zmień ORGANIZATION_ID. Autorezerwacja wyłączona, tylko powiadamiam.")
            else:
                await self.tg.send(f"❌ Nie udało się zarezerwować {slot.fmt()}: {msg[:200]}\n"
                                   f"Sprawdź sam: {BASE}/reservation")
                if self.fits(slot):
                    self.vanished.add(slot.id)
                    self.plan_checks(self.last_seen.get(slot.id), time.time())
            return False
        took = time.monotonic() - started
        self.mode, self.held = "platnosc", slot
        self.held_until = datetime.now() + timedelta(minutes=HOLD_MINUTES)
        self.last_reminder = time.time()
        log(f"✅ Zarezerwowano {slot.fmt()} w {took:.1f} s. Płatność do {self.held_until:%H:%M}.")
        await self.screenshot("rezerwacja-ok")
        await self.tg.send(f"✅ <b>Zarezerwowano {slot.fmt()}</b> ({took:.0f} s)\n"
                           f"⏰ Zapłać do <b>{self.held_until:%H:%M}</b> (30 min), BLIK albo przelew.\n"
                           f"Płatność: w oknie bota albo zaloguj się na telefonie → moje rezerwacje.\n"
                           f"👉 {BASE}/reservation\n\n"
                           + ("💳 <b>Albo wyślij mi tu kod BLIK (6 cyfr)</b>, a zapłacę za Ciebie; "
                              "kwotę potwierdzasz w aplikacji banku.\n" if PLATNOSC_BLIK else "")
                           + "Po zapłacie napisz /zaplacone")
        return True

    def _visible_options(self):
        return self.page.locator("[role=option]:visible")

    async def _step_label(self):
        h = self.page.locator("mat-step-header[aria-selected=true]")
        return " ".join((await h.first.inner_text()).split()) if await h.count() else ""

    async def _click_next(self, wait=True):
        before = await self._step_label()
        await self.page.locator("button:visible").filter(has_text=NEXT_BUTTON).first.click(timeout=T)
        if wait:
            await self._wait_step_change(before)

    async def _wait_step_change(self, before):
        deadline = time.monotonic() + T / 1000
        while time.monotonic() < deadline:
            if await self._step_label() != before:
                await self.page.wait_for_timeout(300)
                return
            await self.page.wait_for_timeout(100)

    async def _appears(self, locator, timeout=T):
        try:
            await locator.first.wait_for(state="visible", timeout=timeout)
            return True
        except PWTimeout:
            return False

    async def _step_profile(self):
        page = self.page
        await page.goto(f"{BASE}/reservation", wait_until="load")
        if not self.logged_in_url():
            raise SessionExpired("przekierowanie na logowanie")
        await page.get_by_text(PKK_LABEL).first.click(timeout=T)
        await page.locator("#profileNumber").click(timeout=T)
        options = self._visible_options()
        if not await self._appears(options):
            raise RuntimeError("brak profilu PKK na liście")
        await options.first.click()
        await page.get_by_text(SINGLE_CENTER_MODE).first.click(timeout=T)
        await page.locator("#word").click(timeout=T)
        await page.locator("#word-input").fill(self.center_name)
        options = self._visible_options()
        exact = options.filter(has_text=re.compile(rf"^\s*{re.escape(self.center_name)}\s*$"))
        target = exact if await self._appears(exact, 3000) else options.filter(has_text=self.center_name)
        if not await self._appears(target, 5000):
            raise RuntimeError(f"nie ma ośrodka {self.center_name!r} w formularzu")
        await target.first.click()
        await self._click_next()

    async def _step_slot(self, slot):
        page = self.page
        await page.locator("mat-radio-button").filter(has_text=PRACTICAL_LABEL).first.click(timeout=T)
        day_label = slot.dt.strftime("%d/%m/%Y")
        panel = page.locator("mat-expansion-panel.day").filter(
            has=page.locator("mat-expansion-panel-header", has_text=day_label))
        if not await self._appears(panel, 8000):
            # Lista dni zaczyna się od domyślnej daty; ustaw datę rozpoczęcia na dzień egzaminu.
            date_input = page.locator("#startDate")
            await date_input.fill(day_label)
            await date_input.press("Enter")
            await date_input.blur()
            if not await self._appears(panel):
                raise RuntimeError(f"dzień {day_label} nie jest już dostępny")
        await panel.first.locator("mat-expansion-panel-header").click()
        row = panel.first.locator("app-timetable-row-exam").filter(has_text=slot.dt.strftime("%H:%M"))
        if not await self._appears(row, 8000):
            raise RuntimeError(f"godzina {slot.dt:%H:%M} nie jest już dostępna")
        before = await self._step_label()
        await row.first.locator("mat-checkbox").click()
        confirm = page.locator("[role=dialog], mat-dialog-container").locator("button").filter(has_text=SLOT_CONFIRM_BUTTON)
        if await self._appears(confirm, 5000):
            await confirm.first.click()
            await self._wait_step_change(before)
        if (await self._step_label()).endswith("Termin"):
            await self._click_next()

    async def _step_language(self):
        polish = self.page.locator("mat-radio-button:visible").filter(has_text=POLISH_LABEL)
        if await self._appears(polish, 5000):
            await polish.first.click()
        await self._click_next()

    async def _wait_confirmed(self):
        page = self.page
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            if not self.logged_in_url():
                raise SessionExpired("wylogowano w trakcie rezerwacji")
            if await page.get_by_text(CONFIRMED_TEXT).first.is_visible() or await page.locator("app-step-payment").first.is_visible():
                return
            alert = page.locator(ALERT_SELECTOR)
            if await alert.count():
                words = (await alert.first.inner_text()).split()
                text = " ".join(w for w in words if w not in {"warning", "error", "info", "close", "check_circle"})
                raise RuntimeError(text or "serwis zgłosił błąd")
            await page.wait_for_timeout(250)
        raise RuntimeError("brak potwierdzenia rezerwacji w ciągu 2 min")

    # ---------- płatność, komendy

    async def payment_watch(self):
        if self.mode != "platnosc":
            return
        if datetime.now() < self.held_until:
            if time.time() - self.last_reminder >= 5 * 60:
                self.last_reminder = time.time()
                left = int((self.held_until - datetime.now()).total_seconds() // 60)
                await self.tg.send(f"⏰ Przypomnienie: zapłać za {self.held.fmt()}, zostało ok. {left} min. "
                                   f"Po zapłacie napisz /zaplacone")
            return
        # 30 minut minęło: sprawdzamy w serwisie, czy zapłacone (żeby nie zarezerwować drugiego terminu).
        status = None
        try:
            for r in await self.call("GET", RESERVATIONS) or []:
                if (r.get("practiceExamDate") == self.held.dt.date().isoformat()
                        and str(r.get("practiceExamTime") or "").startswith(self.held.dt.strftime("%H:%M"))
                        and r.get("organizationId") == self.org_id):
                    status = r.get("status")
                    if status not in ("Cancelled", "Closed"):
                        break
        except Exception as e:
            log(f"Nie sprawdziłem statusu rezerwacji: {e}")
        if status in PAID_STATUSES:
            self.mode = "oplacone"
            await self.tg.send(f"💳 Rezerwacja {self.held.fmt()} opłacona. Teraz tylko powiadamiam o wcześniejszych terminach.")
        elif status == "Cancelled":
            await self.tg.send(f"⌛ Rezerwacja {self.held.fmt()} wygasła bez płatności. Szukam dalej.")
            self.mode, self.held = "szukam", None
        else:
            self.mode = "oplacone"
            await self.tg.send(f"❓ Nie wiem, czy {self.held.fmt()} jest opłacone (status: {status}). "
                               f"Dla bezpieczeństwa tylko powiadamiam. Napisz /szukaj, żeby znowu rezerwować.")

    # ---------- płatność BLIK (kod przychodzi z Telegrama)

    def _frames(self):
        return [self.page.main_frame] + [f for f in self.page.frames if f != self.page.main_frame]

    async def _first_visible(self, selector, timeout_ms=0):
        """Pierwszy widoczny element pasujący do selektora, w stronie albo w ramkach (bramki często używają iframe)."""
        deadline = time.monotonic() + timeout_ms / 1000
        while True:
            for frame in self._frames():
                try:
                    loc = frame.locator(selector)
                    for i in range(min(await loc.count(), 10)):
                        if await loc.nth(i).is_visible():
                            return loc.nth(i)
                except PWError:
                    pass
            if time.monotonic() >= deadline:
                return None
            await self.page.wait_for_timeout(300)

    async def _click_text(self, pattern, timeout_ms=0):
        el = await self._first_visible(
            f"button:text-matches('{pattern}', 'i'), a:text-matches('{pattern}', 'i'), "
            f"[role=button]:text-matches('{pattern}', 'i'), [role=link]:text-matches('{pattern}', 'i'), "
            f"label:text-matches('{pattern}', 'i'), mat-radio-button:text-matches('{pattern}', 'i')", timeout_ms)
        if el is None:
            return False
        await el.click()
        return True

    async def _blik_input(self, timeout_ms=0):
        return await self._first_visible(
            "input[name*=blik i], input[id*=blik i], input[placeholder*=blik i], input[aria-label*=blik i], "
            "input[autocomplete=one-time-code], input[maxlength='6'], input[maxlength='7']", timeout_ms)

    async def pay_blik(self, code):
        code = re.sub(r"\D", "", code)
        started = time.monotonic()
        log("💳 Płacę BLIKiem")
        await self.tg.send("💳 Mam kod, przechodzę do płatności...")
        try:
            # 1. Z kroku „Potwierdzenie” do „Płatność” i dalej do bramki. Klikamy, dopóki nie pojawi się pole BLIK.
            field = None
            for _ in range(8):
                field = await self._blik_input()
                if field or time.monotonic() - started > 90:
                    break
                if await self._click_text("blik"):
                    field = await self._blik_input(2000)
                    if field:
                        break
                if await self._click_text("(zapłać|zaplac|opłać|przejdź do płatności|płatność|zapisz i przejdź dalej|dalej)"):
                    await self.page.wait_for_timeout(1500)
                    try:
                        await self.page.wait_for_load_state("load", timeout=10_000)
                    except PWError:
                        pass
                else:
                    await self.page.wait_for_timeout(1500)
            field = field or await self._blik_input(10_000)
            if field is None:
                raise RuntimeError("nie znalazłem pola na kod BLIK")
            # 2. Wpisanie kodu (jedno pole albo 6 pól po jednej cyfrze).
            if await field.get_attribute("maxlength") == "1":
                await field.click()
                await self.page.keyboard.type(code, delay=60)
            else:
                await field.fill(code)
            for box in ("regulamin", "akceptuj"):
                cb = await self._first_visible(f"label:text-matches('{box}', 'i') input[type=checkbox]")
                if cb and not await cb.is_checked():
                    await cb.check()
            if not await self._click_text("(zapłać|płacę|zaplac|potwierdź|dalej|pay)", 5000):
                await field.press("Enter")
            left_service = not self.page.url.startswith(BASE)
            await self.screenshot("blik-wyslany")
            await self.tg.send("📲 <b>Potwierdź płatność w aplikacji banku</b> (sprawdź, że kwota to opłata za egzamin).")
            # 3. Czekamy na powrót do serwisu albo komunikat o sukcesie.
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                if left_service and self.page.url.startswith(BASE):
                    break
                if await self._first_visible("text=/płatność (została )?(zakończona|przyjęta|zrealizowana)|dziękujemy/i"):
                    break
                await self.page.wait_for_timeout(1000)
        except Exception as e:
            msg = str(e).splitlines()[0] if str(e) else type(e).__name__
            log(f"❌ BLIK nie wyszedł: {msg}")
            await self.screenshot("blik-blad")
            await self._send_screenshot(f"❌ Nie udało się zapłacić BLIKiem ({msg[:150]}). "
                                        f"Zapłać sama do {self.held_until:%H:%M}: w oknie bota albo na telefonie "
                                        f"(info-kierowca.pl → moje rezerwacje). Możesz też wysłać nowy kod.")
            return
        await self._send_screenshot("🧾 Tak wygląda strona po płatności.")
        # 4. Status z serwisu (potrzebna strona info-kierowca.pl).
        if not self.page.url.startswith(BASE):
            try:
                await self.page.goto(f"{BASE}/cases", wait_until="load")
            except PWError:
                pass
        await self.page.wait_for_timeout(5000)
        try:
            for r in await self.call("GET", RESERVATIONS) or []:
                if (r.get("practiceExamDate") == self.held.dt.date().isoformat()
                        and str(r.get("practiceExamTime") or "").startswith(self.held.dt.strftime("%H:%M"))
                        and r.get("status") in PAID_STATUSES):
                    self.mode = "oplacone"
                    await self.tg.send(f"🎉 <b>Opłacone! Egzamin {self.held.fmt()}.</b> "
                                       f"Teraz tylko powiadamiam o wcześniejszych terminach.")
                    return
        except Exception as e:
            log(f"Nie sprawdziłem statusu po płatności: {e}")
        await self.tg.send("ℹ️ Serwis jeszcze nie pokazuje opłaty. Sprawdzę ponownie po 30 min od rezerwacji. "
                           "Jeśli bank potwierdził, napisz /zaplacone.")

    async def _send_screenshot(self, caption):
        try:
            png = await self.page.screenshot()
            await self.tg.send_photo(png, caption)
        except PWError:
            await self.tg.send(caption)

    async def handle_commands(self):
        for cmd in await self.tg.commands():
            blik = re.fullmatch(r"(/blik\s*)?(\d{3}\s?\d{3})", cmd)
            if blik:
                if not PLATNOSC_BLIK:
                    await self.tg.send("Płatność BLIK przez bota jest wyłączona (PLATNOSC_BLIK = False).")
                elif self.mode != "platnosc":
                    await self.tg.send("Nie mam teraz rezerwacji do opłacenia.")
                else:
                    await self.pay_blik(blik.group(2))
                continue
            if cmd.startswith("/zaplacone") and self.held:
                self.mode = "oplacone"
                await self.tg.send(f"👍 OK. Powiadomię tylko o terminach wcześniejszych niż {self.held.fmt()}.")
            elif cmd.startswith("/szukaj"):
                self.mode, self.held, self.paused = "szukam", None, False
                await self.tg.send("🔎 Szukam i rezerwuję od nowa.")
            elif cmd.startswith("/pauza"):
                self.paused = True
                await self.tg.send("⏸️ Autorezerwacja wstrzymana (sprawdzanie i powiadomienia działają). /wznow wznawia.")
            elif cmd.startswith("/wznow"):
                self.paused = False
                await self.tg.send("▶️ Autorezerwacja wznowiona.")
            elif cmd.startswith("/status") or cmd.startswith("/start"):
                b = self.api.budgets
                held = f"\nRezerwacja: {self.held.fmt()}" if self.held else ""
                await self.tg.send(f"ℹ️ Tryb: {self.mode}{' (pauza)' if self.paused else ''}, sprawdzeń: {self.checks}\n"
                                   f"Pilne do: {termin_graniczny():%d.%m}, limit: pełny {b[ONE_CENTER].left()}, "
                                   f"najbliższe {b[MULTI_CENTER].left()}{held}\n"
                                   f"Komendy: /status /pauza /wznow /zaplacone /szukaj\n"
                                   f"Sesja trwa: {int((time.time() - self.logged_in_at) // 60)} min, "
                                   f"łączny czas bez sesji: {int(self.downtime_s // 60)} min")

    # ---------- pętla

    async def run(self):
        await self.setup()
        await self.tg.send(f"🚗 <b>WORD Bot uruchomiony</b>\n{self.center_name}, kat. {CATEGORY_CODES[self.category]}\n"
                           f"Pilne terminy (autorezerwacja{'' if self.auto else ' WYŁĄCZONA'}): do "
                           f"{termin_graniczny():%d.%m.%Y}\nKomendy: /status /pauza /wznow /zaplacone /szukaj")
        log(f"Bot działa. Sprawdzam co ok. {INTERWAL_S} s, na zmianę dwoma endpointami.")
        while True:
            try:
                await self.handle_commands()
                if not self.page.url.startswith(BASE) and self.mode == "platnosc":
                    # Płacisz w oknie bota (bramka płatności): nie ruszamy karty.
                    await asyncio.sleep(3)
                    continue
                if not self.logged_in_url():
                    await self.ensure_logged_in("strona wylogowana")
                await self.payment_watch()
                if not self.warned_expiry and time.time() - self.logged_in_at > 55 * 60:
                    # Serwer kończy sesję po ok. 60 min: uprzedzamy, żeby przerwa bez sesji była jak najkrótsza.
                    self.warned_expiry = True
                    await self.tg.send("⏳ Za ok. 5 min serwis zakończy sesję. Miej mObywatel pod ręką, zaraz wyślę kod.")
                t = time.time()
                due = [p for p in self.planned if p <= t]
                if due:
                    self.planned = [p for p in self.planned if p > t]
                    await self.check(urgent=True)
                elif t >= self.next_check:
                    self.next_check = t + INTERWAL_S
                    await self.check()
            except SessionExpired as e:
                await self.ensure_logged_in(str(e))
            except AwayFromService as e:
                log(f"Karta jest poza serwisem ({str(e)[:60]}), pomijam sprawdzenie")
            except PWError as e:
                log(f"❌ Błąd przeglądarki: {str(e).splitlines()[0]}")
                if "closed" in str(e).lower():
                    raise
            except Exception as e:
                log(f"❌ Błąd: {e!r}")
            await self.keep_alive()
            await asyncio.sleep(3)

    async def analyze_frontend(self):
        """Szuka w publicznym kodzie strony, jak frontend tworzy rezerwację (do bezpośredniego requestu)."""
        await self.ensure_logged_in()
        await self.page.goto(f"{BASE}/reservation", wait_until="load")
        srcs = await self.page.evaluate("() => [...document.scripts].map(s => s.src).filter(Boolean)")
        out = []
        for src in srcs:
            if not src.startswith(BASE):
                continue
            text = await self.page.evaluate("async (u) => (await fetch(u)).text()", src)
            for needle in ("Reservations/create", "Reservations/confirm", "Reservations/reschedule", "payments/",
                           "practiceId", "PlaceReserved"):
                for m in list(re.finditer(re.escape(needle), text))[:6]:
                    out.append(f"===== {src.rsplit('/', 1)[-1]} :: {needle} @ {m.start()}\n"
                               f"{text[max(0, m.start() - 1500): m.start() + 1500]}\n")
        path = DATA_DIR / "analiza_frontendu.txt"
        path.write_text("\n".join(out) or "Nic nie znaleziono.", encoding="utf-8")
        log(f"🔍 Zapisano {len(out)} fragmentów kodu do {path}. Ten plik nie zawiera Twoich danych, możesz go przesłać.")

    async def run_dry(self):
        """Próba formularza na najpóźniejszym dostępnym terminie; tworzenie rezerwacji jest zablokowane."""
        await self.setup()
        slots = await self.fetch(ONE_CENTER)
        if not slots:
            log("Brak terminów do próby.")
            return
        slot = max(slots, key=lambda s: s.dt)
        ok = await self.reserve(slot)
        log("🧪 Próba udana: selektory działają." if ok else "🧪 Próba nieudana: sprawdź zrzut ekranu w folderze zrzuty.")


async def abort(route):
    await route.abort()


async def main():
    dry_run = "--proba" in sys.argv or "--analiza" in sys.argv
    print("=" * 50)
    print("🚗 WORD Bot v2: egzamin praktyczny" + (" [PRÓBA, bez rezerwacji]" if dry_run else ""))
    print("=" * 50)
    tg = Telegram(TELEGRAM_TOKEN, CHAT_ID)
    if not tg.enabled:
        print("⚠️  Brak tokenu Telegrama: powiadomienia tylko w tym oknie.")
    await tg.commands()  # pomija stare wiadomości z czatu

    async with async_playwright() as p:
        # Trwały profil: po restarcie bota sesja często przetrwa, a ciasteczka zostają na dysku tylko u Ciebie.
        context = await p.chromium.launch_persistent_context(
            str(PROFILE_DIR), headless=False, viewport=None,
            args=["--disable-background-timer-throttling", "--disable-backgrounding-occluded-windows",
                  "--disable-renderer-backgrounding"])
        if dry_run:
            # Tryb próby: nic nie może utworzyć rezerwacji ani rozpocząć płatności.
            await context.route("**/payments/**", abort)
            for pattern in ("**/Reservations/create*", "**/Reservations/confirm/**",
                            "**/Reservations/reschedule*", "**/Reservations/cancel*"):
                await context.route(pattern, abort)
        page = context.pages[0] if context.pages else await context.new_page()
        await page.goto(f"{BASE}/reservation", wait_until="load")
        bot = Bot(page, tg, dry_run=dry_run)
        if "--analiza" in sys.argv:
            await bot.analyze_frontend()
            await context.close()
        elif dry_run:
            await bot.run_dry()
            await context.close()
        else:
            await bot.run()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nZatrzymano.")
