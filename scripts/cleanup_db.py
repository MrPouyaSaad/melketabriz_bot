from sqlalchemy import create_engine, text
engine = create_engine('sqlite:///platform.local.db')
with engine.begin() as conn:
    conn.execute(text("DELETE FROM ai_chat_reporter_admins WHERE reporter_id IN (SELECT id FROM reporter_bots WHERE singleton_key = 'ai_chat')"))
    conn.execute(text("DELETE FROM reporter_bots WHERE singleton_key = 'ai_chat'"))
    conn.execute(text("DELETE FROM ai_chat_reporter_challenge"))
print('Database cleaned')
