# lxc110 · srv-print3d · 192.168.10.100 (pve3)

CT do negócio de impressão 3D. Ubuntu 24.04, 4 vCPU, 6 GB RAM, 64 GB em `local-lvm`,
unprivileged + nesting, mesmo `lxc.idmap` dos outros CTs (uid/gid 1000 mapeado).
Docker + Komodo Periphery (`connect_as = "srv-print3d"`), repo em `/root/homelab`, dados em `/opt/docker`.
Backup diário 03:00 no job do pve3 (`backup-media`, keep-last=5).

Stacks:
- `print3d-filament`  → spoolman (:7912) — estoque de filamento, R$/g por carretel; ligado ao FarolPrint (preço e consumo por rolo)
- `print3d-models`    → manyfold (:3214) — biblioteca STL/3MF (`/opt/docker/manyfold/libraries`)
- `print3d-inventory` → inventree (:8090; server, worker, postgres 17, redis, caddy) — insumos, reposição, produtos com BOM.
  Segredos em `/opt/docker/inventree/inventree.env` (chmod 600, inclui a senha inicial do admin).
- `print3d-calc`      → nginx (:8095) — calculadora de preço/orçamento; `/spoolman/` é proxy para o Spoolman.
- `print3d-agents`   → print3d-agents (Python puro, sem porta) — agentes no WhatsApp (um grupo por agente na Comunidade "Impressão 3D"):
  Curador (Printables, filtro de licença comercial + IA), Custo (malha STL/3MF ou 3MF fatiado/G-code), Anunciante
  (rascunho ML/Shopee), Estoque (Spoolman+InvenTree → Vikunja Compras), Pedidos (texto livre → Vikunja), Gerente
  (relatório semanal), Atendente/pedidos do ML (ligam com ML_CLIENT_ID/SECRET/REFRESH_TOKEN). Tudo que sai para fora
  é rascunho com botões. Estado e segredos em `/opt/docker/print3d-agents` (secrets.env 600, config.json editável
  ou via `/config`). IA: Gemini (flash-lite p/ tarefas, 3.5-flash p/ textos). Depois de mudar código: `docker restart print3d-agents`.
- `print3d-printer`  → farolprint 0.27.0 (painel :7100, Moonraker :7125) — ponte da Anycubic Kobra X em modo LAN.
  Dados em `/opt/docker/farolprint`. O Moonraker exige chave de API (`X-Api-Key`; uma do HA, outra do Orca) e fica só na rede interna. No ar desde 01/12/2026; impressora em 192.168.0.14 (reserva DHCP no Omada).
  Secagem do ACE 2 Pro: macros `SECAR_<material>` e `PARAR_SECAGEM` no painel, chamadas pelo Home Assistant
  (`rest_command.kobra_macro`, automações `ace_secagem_*`). O Moonraker responde "ok" mesmo em falha: conferir pela potência.
- `print3d-ha`       → ponte FarolPrint → MQTT do HA (Python puro, sem porta): ACE, rolos, estoque do Spoolman, custos e última impressão para o
  dashboard Trabalho. Também atualiza no FarolPrint o kWh da CELESC B1 com tributos e bandeira (ANEEL + CELESC, a cada 6 h).
  Usa a conta Operador do FarolPrint; segredos em `/opt/docker/print3d-ha/secrets.env` (600).
  Também põe no Local do rolo no Spoolman a posição associada no FarolPrint (rolo retirado volta para "Estoque") e grava
  os arquivos da página em `/opt/docker/print3d-portal/dados`.
- `print3d-portal`   → página de acompanhamento (:8096, só aceita o NPM): nginx com arquivos, sem segredos nem controles.
  Lê `print3d-portal/dados` (print3d-ha, a cada 20 s) e `print3d-agents/portal/pedidos.json` (agentes, a cada 3 min).

Acesso externo (NPM hosts 93–98, todos com a lista de acesso "Trabalho"; **nunca tirar a lista de nenhum**):
`trabalho` (página), `farol`, `estoque` (`/web/`), `modelos`, `filamentos`,
`calculadora` em `.ihome.dev.br`. O NPM manda `CDN-Cache-Control: no-store` (o cache do Cloudflare não passa pela senha).
InvenTree: `INVENTREE_TRUSTED_ORIGINS` no inventree.env; FarolPrint: `FAROLPRINT_EXTRA_ORIGINS`. O Moonraker (:7125) não é publicado.
InvenTree com "If you see this text… INVE-E1": faltam os arquivos da interface (o compose não os copia). Rodar na instalação e
**depois de toda troca de imagem**: `docker exec inventree-server sh -c "cd /home/inventree && invoke static"` (só mexe em `data/static`).
Manyfold: `MULTIUSER=enabled` (pede login; cadastro público desligado); recriar com `--env-file .env`. Biblioteca dos agentes: `/libraries/Catalogo`.
Se a calculadora der 403 depois de um `git pull` que recrie a pasta: `docker restart print3d-calc`.
- planejado: `stack-agents`.

Pedidos: Vikunja do CT 103 (tasks.ihome.dev.br), projeto "Impressão 3D" → Pedidos (kanban), Compras, Ideias de produtos.

Por enquanto fora do Komodo (onboarding do Periphery pendente): deploy com
`docker compose -p <stack> --env-file .env -f lxc200-print3d/<stack>/docker-compose.yml up -d`.
