# Ireland_Job_Alerts

Checks company job feeds every few minutes and sends new matching roles in Ireland to Telegram.

- `config/settings.yaml`: role keywords, exclusions, locations
- `config/companies.yaml`: employers to watch
- `src/`: the checker
- `state/state.json`: roles already seen (updated automatically)

Secrets required (Settings > Secrets and variables > Actions): `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.
