"""SALES-ADV-01: las solicitudes de cotización se vuelven oportunidades de un pipeline de ventas.

Aditiva y no destructiva sobre ``web_quote_requests`` (ADR-C10, sin un segundo modelo de prospectos):
- ``origin`` ('web' para todas las existentes, 'manual' para las que capture el equipo).
- ``title``, ``estimated_value`` y ``probability`` (0–100) opcionales.
- ``privacy_accepted_at`` admite NULL: solo las solicitudes del sitio público registran aceptación del
  aviso de privacidad; las existentes conservan su valor.

Revision ID: c13000000001
Revises: c12000000001
"""
from alembic import op
import sqlalchemy as sa

revision = 'c13000000001'
down_revision = 'c12000000001'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('web_quote_requests', sa.Column('origin', sa.String(10), nullable=False, server_default='web'))
    op.add_column('web_quote_requests', sa.Column('title', sa.String(180), nullable=True))
    op.add_column('web_quote_requests', sa.Column('estimated_value', sa.Numeric(14, 2), nullable=True))
    op.add_column('web_quote_requests', sa.Column('probability', sa.Integer(), nullable=True))
    op.create_check_constraint('ck_web_requests_origin', 'web_quote_requests', "origin IN ('web', 'manual')")
    op.create_check_constraint('ck_web_requests_probability', 'web_quote_requests',
                               'probability IS NULL OR (probability >= 0 AND probability <= 100)')
    op.create_check_constraint('ck_web_requests_value', 'web_quote_requests',
                               'estimated_value IS NULL OR estimated_value >= 0')
    with op.batch_alter_table('web_quote_requests') as batch:
        batch.alter_column('privacy_accepted_at', existing_type=sa.DateTime(), nullable=True)


def downgrade():
    # Las oportunidades manuales no tienen aceptación de privacidad; se usa su fecha de alta para poder
    # restaurar NOT NULL sin borrar datos.
    op.execute("UPDATE web_quote_requests SET privacy_accepted_at = created_at WHERE privacy_accepted_at IS NULL")
    with op.batch_alter_table('web_quote_requests') as batch:
        batch.alter_column('privacy_accepted_at', existing_type=sa.DateTime(), nullable=False)
    op.drop_constraint('ck_web_requests_value', 'web_quote_requests', type_='check')
    op.drop_constraint('ck_web_requests_probability', 'web_quote_requests', type_='check')
    op.drop_constraint('ck_web_requests_origin', 'web_quote_requests', type_='check')
    op.drop_column('web_quote_requests', 'probability')
    op.drop_column('web_quote_requests', 'estimated_value')
    op.drop_column('web_quote_requests', 'title')
    op.drop_column('web_quote_requests', 'origin')
