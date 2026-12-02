# Rewind com horários no fuso local (TZ) em vez de UTC.
# O upstream calcula hora/dia/semana/mês com strftime(..., 'unixepoch') no SQLite e corta os anos em
# 00:00Z, sem opção de fuso → relógio de audição 3 h adiantado e músicas depois das 21 h no dia seguinte.
# Patch: 'unixepoch' → 'unixepoch','localtime' (SQLite usa o TZ do container, por isso o tzdata) e limites
# de ano/intervalo em hora local. Quando o upstream tiver opção de fuso, voltar para a imagem pura.
FROM bernardogiordano/rewind:latest
RUN apk add --no-cache tzdata \
 && sed -i "s/'unixepoch')/'unixepoch', 'localtime')/g" dist/server/server.js dist/server/soundtrack.js \
 && sed -i 's/T00:00:00Z`/T00:00:00`/g' dist/server/server.js \
 && ! grep -q "'unixepoch')" dist/server/server.js dist/server/soundtrack.js \
 && ! grep -q 'T00:00:00Z`' dist/server/server.js
