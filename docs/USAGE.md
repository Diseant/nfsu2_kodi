# Użytkowanie / Usage

## Menu główne

Po otwarciu addonu: własne UI (splash / lista) z zakładkami m.in.:

- **Graj** — start freeroam
- **Cloud** — seed / sync
- **Grafika / Gra / Dźwięk / Mody / Kontroler / Runtime / Info**

Języki UI: **pl_PL**, **en_GB** (`resources/language/`).

## Cloud seed

1. Wejdź w **Cloud** (lub ustawienia Kodi addonu → kategoria Cloud).
2. Wklej **cloud seed / passphrase** z nfsu2.xyz (dokładnie, ze spacjami/myślnikami).
3. Seed trafia do localStorage strony przed JS gry → logowanie vault / cloud saves.

Ustawienia powiązane:

| ID | Rola |
|----|------|
| `cloud_seed` | Hasło / seed cloud |
| `seed_registry` | Rejestracja seed w torze CDP |
| `roam_name` / `license_plate` | Preferencje nick / tablica |
| `roam_default` / `online_default` | Domyślne tryby play |

Seed **nie jest** commitowany do repo — żyje w `addon_data` / ustawieniach Kodi użytkownika.

## Play flow

1. Splash (logo + Loading) zakrywa lobby marketingowe.
2. CDP wstrzykuje seed, grafikę (ini / quality), auto-Play.
3. Po live freeroam splash znika; marketing lobby zostaje schowany.
4. Menu gry (pause, location, settings strony) pozostają widoczne i klikalne.

Landing preview / karty news **nie** powinny się pokazywać podczas sesji.

## Pilot i pad

- Mapowanie przycisków: zakładka **Kontroler**.
- Przed freeroam: D-pad / A / B → strzałki / Enter / Escape (menu strony).
- W freeroam: pad natywnie w Chrome; gdy otwarte menu strony — mostek klawiszy wraca.
- **Home / Stop / Exit** — natychmiastowe wyjście do Kodi.
- **Back** krótko → Escape (menu gry) albo modal wyjścia (przed grą).
- **Back** przytrzymany / 3× szybko → wyjście do Kodi.

## Głośność

- VOL+ / VOL− / Mute sterują **Pulse** (jak poziom Kodi) i gainem w stronie.
- OSD: duży procent + pasek (opcjonalnie ikony aktywnego skina Kodi).
- Snapshot przed handoff: `addon_data/.../kodi_volume.json`.

## Wyjście

- Modal UG2 („Wyjść do Kodi?”) — Tak / Nie.
- Po wyjściu: Chrome + cage stop, Kodi wraca (LE).

## Ustawienia jakości

- Profiler automatyczny (Chromebook / soft GPU → profil „potato”).
- Preferencje FPS, fullscreen, język gry, filmy, śnieg/extras — w UI / `settings.xml`.
- Na słabym GPU śnieg i ciężkie extras są wymuszane off, chyba że user świadomie zmieni.

## English summary

Set your nfsu2 **cloud seed**, press **Play**, wait for the splash to clear into freeroam. Volume keys update Pulse and the on-screen bar/%. Short Back/Escape drives in-game site menus; Home/Stop/hold-Back exit to Kodi. Quality auto-profiles weak GPUs (Chromebooks).
