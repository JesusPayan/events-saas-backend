"""WEB-01: comandos para cron (correos pendientes, recordatorios y limpieza de imágenes huérfanas).

    flask --app app:create_app website send-notifications
    flask --app app:create_app website reminders
    flask --app app:create_app website cleanup-media
    flask --app app:create_app payments reminders      (PAY-03)
"""
import click
from flask.cli import AppGroup


def register_website_cli(app):
    group = AppGroup("website", help="Tareas de EasiAcc Web.")

    @group.command("send-notifications")
    @click.option("--limit", default=50, show_default=True)
    def send_notifications(limit):
        from app.services.website_service import send_pending_deliveries
        click.echo(f"Correos enviados: {send_pending_deliveries(limit)}")

    @group.command("reminders")
    def reminders():
        from app.services.website_service import queue_reminders
        click.echo(f"Notificaciones creadas: {queue_reminders()}")

    @group.command("cleanup-media")
    def cleanup_media():
        from app.services.website_service import cleanup_orphan_files
        click.echo(f"Archivos huérfanos eliminados: {cleanup_orphan_files()}")

    app.cli.add_command(group)

    # PAY-03: recordatorios internos de pagos de contratos (idempotente; programar cada hora).
    payments = AppGroup("payments", help="Tareas de pagos de contratos.")

    @payments.command("reminders")
    def payment_reminders():
        from app.services.payment_schedule_service import queue_payment_reminders
        click.echo(f"Recordatorios de pago creados: {queue_payment_reminders()}")

    app.cli.add_command(payments)

    # CFDI-01 (AGENDA-BILLING-01): timbra las facturas pendientes de los cobros de EasiAcc (programar cada 15 min).
    # Sin la bandera billing.cfdi, sin PAC (CFDI_PROVIDER) o sin datos del emisor no hace nada.
    billing = AppGroup("billing", help="Tareas de cobros de EasiAcc.")

    @billing.command("cfdi-run")
    @click.option("--limit", default=50, show_default=True, type=click.IntRange(1, 500))
    def cfdi_run(limit):
        from app.services.billing.cfdi_service import process_due
        click.echo(f"Facturas CFDI: {process_due(limit=limit)}")

    app.cli.add_command(billing)
