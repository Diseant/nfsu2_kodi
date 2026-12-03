# Publikacja na GitHub

Repo docelowe: **https://github.com/Diseant/nfsu2_kodi**  
Gałąź: `main`

## Jednorazowe logowanie (`gh`)

```bash
export PATH="/path/to/nfsu2_kodi/.tools:$PATH"   # lub zainstaluj gh systemowo
gh auth login --hostname github.com --git-protocol https --web
# zaloguj się jako Diseant i zatwierdź uprawnienia repo
```

Albo token:

```bash
printf '%s' "$GH_TOKEN" | gh auth login --hostname github.com --with-token
```

Wymagane scopes (classic PAT): `repo`, `read:org`.

## Utworzenie / push

Z katalogu repo (już zainicjalizowanego lokalnie):

```bash
cd /home/kamil/Projekty/nfsu2_kodi

# jeśli repo jeszcze nie istnieje:
gh repo create Diseant/nfsu2_kodi --public --source=. --remote=origin --push \
  --description "Underground 2 Revived — Kodi launcher for nfsu2.xyz"

# jeśli remote już jest (pusty lub istniejący):
git remote add origin https://github.com/Diseant/nfsu2_kodi.git 2>/dev/null || true
git push -u origin main
```

Bez force-push na `main`, chyba że świadomie wymieniasz historię.

## Co jest w commicie

- `plugin.program.nfsu2/` (źródła + bin/*.tar.gz bootstrap)
- `docs/`, `README.md`, `LICENSE`, `scripts/pack_zip.sh`, `.gitignore`
- bez zipów historycznych, `compat-stage/`, sekretów i wypakowanych deps
