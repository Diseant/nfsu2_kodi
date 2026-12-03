# Ograniczenia / Limitations

## Chromebook / soft GPU

- Wykrywanie Chromebooka / słabego GPU → profil **potato** (SwiftShader / obniżone ustawienia).
- Freeroam działa, ale FPS i jakość grafiki są mocno ograniczone względem desktop GPU.
- Ciężkie efekty (np. śnieg) są domyślnie wyłączane polityką jakości, chyba że użytkownik je świadomie włączy.
- Częste CDP / DOM nuke na słabym CPU powodowały flicker — interwały są celowo wolniejsze.

## LibreELEC / CoreELEC

- Główny tor to **x86_64 Generic** z cage GBM.
- Inne SoC / V4L / brak WebGPU mogą nie wystartować CFT — sprawdzaj `engine.log`.
- Podczas gry Kodi jest zatrzymane (handoff DRM); nie jest to „okno obok Kodi”.

## Lobby vs menu gry

- Celowo chowane jest **marketingowe lobby** (nav, news, donate, …).
- Menu freeroam (pause, location, settings strony) muszą zostać — to nie bug, że „coś” widać nad canvasem.
- Landing / preview canvas nie powinien się pojawiać po starcie freeroam; jeśli wróci, zaktualizuj addon.

## Windows / macOS

- Brak Linuxowego cage DRM — sesja to Chrome for Testing pod Kodi hosta.
- Ścieżki / sandbox OS mogą wymagać ręcznego wskazania przeglądarki.

## Bezpieczeństwo

- **Nie commituj** cloud seed, haseł SSH LibreELEC ani `addon_data`.
- Seed trzymany w ustawieniach Kodi użytkownika.

## English

Expect potato/SwiftShader quality on Chromebooks. LE/CE x86_64 DRM cage is the primary path; other devices may fail WebGPU. Marketing lobby is hidden on purpose; in-game site menus must remain. Never commit seeds or device passwords.
