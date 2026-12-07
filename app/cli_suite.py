"""AGENDA-CORE-01: tareas de operación de EasiAcc Suite. AGENDA-BOOKING-02: tareas de EasiAcc Agenda (cron)."""
import click
from flask.cli import AppGroup


def register_suite_cli(app):
    group = AppGroup("suite", help="Tareas de EasiAcc Suite.")

    @group.command("sync-roles")
    def sync_roles():
        """Agrega a los roles existentes los permisos nuevos de su plantilla (idempotente, solo aditivo)."""
        from app.services.members_service import sync_existing_roles
        click.echo(f"Roles revisados: {sync_existing_roles()}")

    app.cli.add_command(group)

    agenda = AppGroup("agenda", help="Tareas de EasiAcc Agenda (cron).")

    @agenda.command("expire-holds")
    def expire_holds():
        """Vence apartados de pago cuyo plazo terminó y entradas de la lista de espera cuyo rango pasó (idempotente; cron)."""
        from app.services.agenda_booking_service import expire_holds as run
        from app.services.agenda_waitlist_service import expire as expire_waitlist
        click.echo(f"Apartados vencidos: {run()} · lista de espera vencida: {expire_waitlist()}")

    @agenda.command("reconcile-payments")
    def reconcile_payments():
        """Revisa en Mercado Pago los anticipos en línea recientes sin pago y vence enlaces expirados (cron 10 min)."""
        from app.services.agenda_payment_service import reconcile
        result = reconcile()
        click.echo(f"Enlaces revisados: {result['checked']} · con error: {result['errors']} · "
                   f"vencidos: {result['expired']}")

    @agenda.command("notifications")
    @click.option("--limit", default=50, show_default=True, help="Máximo de avisos a enviar en esta corrida.")
    def notifications(limit):
        """Encola recordatorios de citas y envía los avisos pendientes a clientes (cron cada 5 min)."""
        from app.services.agenda_notification_service import run
        r = run(limit=limit)
        click.echo(f"Recordatorios encolados: {r['reminders_queued']} · enviados: {r['sent']} · "
                   f"omitidos: {r['skipped']} · fallidos: {r['failed']} · por reintentar: {r['retry']}")

    app.cli.add_command(agenda)
