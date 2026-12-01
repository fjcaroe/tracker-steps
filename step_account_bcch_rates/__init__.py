from datetime import datetime, time, timedelta, timezone

from . import company


def schedule_after_publication(env):
    cron = env.ref('currency_rate_live.ir_cron_currency_update')
    if (cron.interval_number, cron.interval_type) != (1, 'days'):
        return
    companies = env['res.company'].search([
        ('parent_id', '=', False), ('currency_interval_unit', 'in', ['daily', 'weekly', 'monthly']),
    ])
    if not companies or any(record.currency_provider != 'mindicador' or record.currency_id.name != 'CLP'
                            for record in companies):
        return
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    next_call = datetime.combine(now.date(), time(16))
    cron.nextcall = next_call + timedelta(days=1) if next_call <= now else next_call
