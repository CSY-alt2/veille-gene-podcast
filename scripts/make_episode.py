#!/usr/bin/env python3
"""Fabrique les épisodes du podcast à partir des scripts de dialogue.

Pour chaque fichier episodes/AAAA-MM-JJ.json qui n'a pas encore son MP3 :
  1. chaque réplique est lue par sa voix (A ou B) avec edge-tts ;
  2. les répliques sont assemblées en un seul MP3 avec ffmpeg ;
puis le flux RSS (site/feed.xml) et la page d'accueil (site/index.html)
sont régénérés à partir de tous les épisodes.

Variables d'environnement facultatives :
  BASE_URL      adresse publique du site (GitHub Pages par défaut)
  VOICE_A/B     voix edge-tts des deux intervenants
  TTS_RATE      débit de lecture (« +8% » par défaut)
  TTS_DRY_RUN=1 remplace la synthèse vocale par du silence (test local)

Une entrée {"pause": true} dans "lines" marque un changement de rubrique
(silence plus long). Les sigles et symboles de gènes sont réécrits pour la
voix d'après scripts/prononciation.json ; les symboles absents de ce fichier
sont épelés automatiquement.
"""
import asyncio
import datetime
import email.utils
import html
import json
import re
import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
EPISODES = ROOT / "episodes"
SITE = ROOT / "site"
AUDIO = SITE / "audio"

BASE_URL = os.environ.get(
    "BASE_URL", "https://csy-alt2.github.io/veille-gene-podcast"
).rstrip("/")
VOICES = {
    "A": os.environ.get("VOICE_A", "fr-FR-DeniseNeural"),
    "B": os.environ.get("VOICE_B", "fr-FR-HenriNeural"),
}
DRY_RUN = os.environ.get("TTS_DRY_RUN") == "1"
RATE = os.environ.get("TTS_RATE", "+8%")
LEXICON = {k: v for k, v in json.loads(
    (ROOT / "scripts" / "prononciation.json").read_text(encoding="utf-8")).items()
    if not k.startswith("_")}

PODCAST_TITLE = "Veille néphrogénétique"
PODCAST_DESC = (
    "Veille bibliographique hebdomadaire en néphrogénétique, ARN, "
    "thérapeutique et éthique en génétique. Épisodes générés automatiquement."
)
PODCAST_AUTHOR = "Clément Sauvestre"
PAUSE_S = 0.35  # silence entre deux répliques
SECTION_PAUSE_S = 1.1  # silence entre deux rubriques

NOMBRES = ["zéro", "un", "deux", "trois", "quatre", "cinq", "six", "sept", "huit", "neuf", "dix",
           "onze", "douze", "treize", "quatorze", "quinze", "seize", "dix-sept", "dix-huit",
           "dix-neuf", "vingt"]
# Symbole de type gène : au moins deux majuscules puis un chiffre (TBC1D7, KCNJ10…)
GENE_RE = re.compile(r"\b[A-Z]{2,}[0-9][A-Z0-9]*\b")


def epeler(match):
    out = []
    for chunk in re.findall(r"[A-Z]+|[0-9]+", match.group(0)):
        if chunk.isdigit():
            out.append(NOMBRES[int(chunk)] if int(chunk) <= 20 else chunk)
        else:
            out.append(" ".join(chunk))
    return " ".join(out)


def prononcer(text):
    for terme in sorted(LEXICON, key=len, reverse=True):
        text = re.sub(rf"(?<![\w-]){re.escape(terme)}(?![\w-])", LEXICON[terme], text)
    return GENE_RE.sub(epeler, text)


def run(cmd):
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def silence(path, seconds):
    run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
         "-t", f"{seconds:.2f}", "-c:a", "libmp3lame", "-b:a", "48k", str(path)])


async def synth(text, voice, path):
    if DRY_RUN:
        silence(path, max(1.0, len(text) / 15))
        return
    import edge_tts  # importé ici pour que le mode test n'en ait pas besoin

    for attempt in range(3):
        try:
            await edge_tts.Communicate(prononcer(text), voice, rate=RATE).save(str(path))
            return
        except Exception as exc:  # le service répond parfois mal : on réessaie
            if attempt == 2:
                raise
            print(f"  nouvel essai après erreur : {exc}", file=sys.stderr)
            await asyncio.sleep(5)


def load_episode(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    for key in ("title", "date", "lines"):
        if key not in data:
            sys.exit(f"{path.name} : champ « {key} » manquant")
    for i, line in enumerate(data["lines"], 1):
        if line.get("pause"):
            continue
        if line.get("speaker") not in VOICES or not line.get("text", "").strip():
            sys.exit(f"{path.name} : réplique {i} invalide (speaker A ou B, texte non vide)")
    return data


def make_jingle(path):
    """Deux notes douces (mi puis la), générées : pas de droits d'auteur."""
    run(["ffmpeg", "-y",
         "-f", "lavfi", "-i", "sine=frequency=659:duration=0.22",
         "-f", "lavfi", "-i", "sine=frequency=880:duration=0.5",
         "-filter_complex",
         "[0]afade=t=out:st=0.12:d=0.1[a];[1]afade=t=out:st=0.15:d=0.35[b];"
         "[a][b]concat=n=2:v=0:a=1,volume=0.25,aresample=24000",
         "-ac", "1", "-c:a", "libmp3lame", "-b:a", "48k", str(path)])


def build_audio(ep, out_mp3):
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        pause = tmp / "pause.mp3"
        silence(pause, PAUSE_S)
        long_pause = tmp / "pause_longue.mp3"
        silence(long_pause, SECTION_PAUSE_S)
        jingle = tmp / "jingle.mp3"
        make_jingle(jingle)
        parts = [jingle, long_pause]
        for i, line in enumerate(ep["lines"]):
            if line.get("pause"):
                parts.append(long_pause)
                continue
            part = tmp / f"{i:03d}.mp3"
            print(f"  réplique {i + 1}/{len(ep['lines'])} ({line['speaker']})")
            asyncio.run(synth(line["text"], VOICES[line["speaker"]], part))
            parts += [part, pause]
        parts += [long_pause, jingle]
        listing = tmp / "list.txt"
        listing.write_text("".join(f"file '{p}'\n" for p in parts), encoding="utf-8")
        run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(listing),
             "-ac", "1", "-ar", "24000", "-c:a", "libmp3lame", "-b:a", "64k",
             "-metadata", f"title={ep['title']}",
             "-metadata", f"artist={PODCAST_AUTHOR}",
             str(out_mp3)])


def duration_s(mp3):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(mp3)],
        check=True, capture_output=True, text=True).stdout
    return int(float(out.strip()))


def rfc822(date_str):
    d = datetime.datetime.strptime(date_str, "%Y-%m-%d").replace(
        hour=9, tzinfo=datetime.timezone.utc)
    return email.utils.format_datetime(d)


def write_feed(episodes):
    e = html.escape
    items = []
    for ep, mp3 in episodes:
        secs = duration_s(mp3)
        url = f"{BASE_URL}/audio/{mp3.name}"
        items.append(f"""    <item>
      <title>{e(ep['title'])}</title>
      <description>{e(ep.get('description', ''))}</description>
      <pubDate>{rfc822(ep['date'])}</pubDate>
      <guid isPermaLink="false">veille-gene-{ep['date']}</guid>
      <enclosure url="{e(url)}" length="{mp3.stat().st_size}" type="audio/mpeg"/>
      <itunes:duration>{secs // 60}:{secs % 60:02d}</itunes:duration>
    </item>""")
    feed = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
  <channel>
    <title>{e(PODCAST_TITLE)}</title>
    <link>{e(BASE_URL)}/</link>
    <description>{e(PODCAST_DESC)}</description>
    <language>fr-fr</language>
    <itunes:author>{e(PODCAST_AUTHOR)}</itunes:author>
    <itunes:explicit>false</itunes:explicit>
    <itunes:block>Yes</itunes:block>
    <itunes:category text="Science"><itunes:category text="Life Sciences"/></itunes:category>
{chr(10).join(items)}
  </channel>
</rss>
"""
    (SITE / "feed.xml").write_text(feed, encoding="utf-8")

    rows = "\n".join(
        f'<li><strong>{e(ep["title"])}</strong> ({ep["date"]})<br>'
        f'<audio controls preload="none" src="audio/{mp3.name}"></audio></li>'
        for ep, mp3 in episodes)
    (SITE / "index.html").write_text(f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(PODCAST_TITLE)}</title>
<style>body{{font-family:system-ui,sans-serif;max-width:40rem;margin:2rem auto;padding:0 1rem}}
li{{margin:1rem 0}} audio{{width:100%}}</style></head>
<body><h1>{e(PODCAST_TITLE)}</h1>
<p>Flux à ajouter dans votre appli de podcasts : <code>{e(BASE_URL)}/feed.xml</code></p>
<ul>
{rows}
</ul></body></html>
""", encoding="utf-8")


def main():
    AUDIO.mkdir(parents=True, exist_ok=True)
    built = []
    for path in sorted(EPISODES.glob("*.json")):
        ep = load_episode(path)
        mp3 = AUDIO / f"{path.stem}.mp3"
        if not mp3.exists():
            print(f"Fabrication de {mp3.name}")
            build_audio(ep, mp3)
        built.append((ep, mp3))
    built.sort(key=lambda x: x[0]["date"], reverse=True)
    write_feed(built)
    print(f"{len(built)} épisode(s) dans le flux.")


if __name__ == "__main__":
    main()
