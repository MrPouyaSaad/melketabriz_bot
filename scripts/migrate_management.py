"""Additive management schema only. Requires operator-selected DATABASE_URL."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from core.db import engine
from core.models import BotAdministrator, ManagementChallenge, PublishingDestinationProof

if __name__=='__main__':
    for model in (BotAdministrator,ManagementChallenge,PublishingDestinationProof):
        model.__table__.create(engine,checkfirst=True)
    engine.dispose()
    print('MANAGEMENT additive schema ready; legacy destinations require new control proof')
