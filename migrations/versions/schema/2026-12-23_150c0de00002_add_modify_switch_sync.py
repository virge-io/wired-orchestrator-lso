"""Add the workflow that pushes the configuration to a campus switch.

Revision ID: 150c0de00002
Revises: 150c0de00001
Create Date: 2026-12-23 23:00:00.000000

"""

from alembic import op
from orchestrator.core.migrations.helpers import create_workflow, delete_workflow
from orchestrator.core.targets import Target

revision = "150c0de00002"
down_revision = "150c0de00001"
branch_labels = None
depends_on = None

workflow = {
    "name": "modify_switch_sync",
    "target": Target.MODIFY,
    "is_task": False,
    "description": "Push config to switch",
    "product_type": "Switch",
}


def upgrade() -> None:
    create_workflow(op.get_bind(), workflow)


def downgrade() -> None:
    delete_workflow(op.get_bind(), workflow["name"])
