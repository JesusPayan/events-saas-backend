"""WEB-01: comandos para cron (correos pendientes, recordatorios y limpieza de imágenes huérfanas).

    flask --app app:create_app website send-notifications
    flask --app app:create_app website reminders
    flask --app app:create_app website cleanup-media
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
