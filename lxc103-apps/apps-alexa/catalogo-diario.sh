#!/bin/sh
# Reenvia à Amazon o catálogo da biblioteca do Navidrome (skill de música "iHome Music"),
# para música nova também tocar por voz. Roda no CT 103 por /etc/cron.d/alexa-catalogo.
# IDs dos catálogos em /opt/docker/alexa-skill/music_catalogs.txt ("nome tipo id" por linha).
set -e
rm -rf /tmp/alexa-cat
docker exec alexa-busca sh -c 'rm -rf /tmp/cat && python music.py catalogo /tmp/cat'
docker cp alexa-busca:/tmp/cat /tmp/alexa-cat
docker exec music-assistant-skill rm -rf /tmp/cat
docker cp /tmp/alexa-cat music-assistant-skill:/tmp/cat
while read -r nome tipo id; do
  docker exec music-assistant-skill ask smapi upload-catalog -c "$id" -f "/tmp/cat/$nome.json" >/dev/null
  echo "$(date '+%F %T') $nome enviado"
done < /opt/docker/alexa-skill/music_catalogs.txt
