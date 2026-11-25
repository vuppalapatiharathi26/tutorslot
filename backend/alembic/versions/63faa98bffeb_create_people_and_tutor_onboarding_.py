"""create people and tutor onboarding tables

Revision ID: 63faa98bffeb
Revises: 0001
Create Date: 2026-11-24 13:59:38.531661

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '63faa98bffeb'
down_revision: Union[str, None] = '0001'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
