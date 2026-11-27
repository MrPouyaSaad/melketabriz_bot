SELECT created_at, category, message, bot_id, http_status FROM app_logs WHERE category ILIKE '%miniapp%' ORDER BY created_at DESC LIMIT 20;
