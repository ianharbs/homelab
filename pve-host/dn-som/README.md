# dn-som

Análise de som do DroppedNeedle (CT 102) só de madrugada: o timer `dn-som-noite` despausa às 01:00 e
o `dn-som-dia` pausa às 07:00 (o pve esquenta; ver `cpu-power-limit`). O que já foi analisado continua
servindo durante o dia. A biblioteca inteira leva ~26 h de CPU, então umas 4–5 madrugadas.

    install -m 755 dn-som.py /usr/local/bin/
    cp dn-som@.service dn-som-noite.timer dn-som-dia.timer /etc/systemd/system/
    systemctl daemon-reload && systemctl enable --now dn-som-noite.timer dn-som-dia.timer

`dn-som.py status` mostra o progresso. Senha do DN: `/root/.config/droppedneedle/senha`.
