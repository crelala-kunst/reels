#!/bin/sh
# Encrypt music/*.m4a -> music-enc/*.enc (after tools/music_pool.py). Key: work/music.key (= GitHub secret MUSIC_KEY).
set -e
mkdir -p music-enc
for f in music/*.m4a; do
  [ -f "music-enc/$(basename "$f").enc" ] && continue   # keep existing files byte-identical
  openssl enc -aes-256-cbc -pbkdf2 -salt -pass file:work/music.key -in "$f" -out "music-enc/$(basename "$f").enc"
done
echo "$(ls music-enc | wc -l) Dateien verschlüsselt"
