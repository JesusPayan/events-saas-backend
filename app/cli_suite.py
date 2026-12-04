"""AGENDA-CORE-01: tareas de operación de EasiAcc Suite."""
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
