# Nightly saved-link cache refresh

The timer only invokes a lightweight due check. The persisted superadmin setting
controls the actual local run time (default `03:30`, `Asia/Tehran`). A database
lease prevents overlap with another timer, server process, or manual refresh.

After deploying the release and running `init_db`, install but do not start the
units until the operator has reviewed the environment:

```bash
sudo install -m 644 deploy/advisor24-link-refresh.service /etc/systemd/system/
sudo install -m 644 deploy/advisor24-link-refresh.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now advisor24-link-refresh.timer
systemctl list-timers advisor24-link-refresh.timer
journalctl -u advisor24-link-refresh.service -n 100 --no-pager
```

One manual server-side verification (still using the same database lease):

```bash
cd /opt/advisor24/current
/opt/advisor24/.venv/bin/python scripts/refresh_search_link_cache.py
```

Do not delete `runtime_data`, the application database, or existing snapshot
files during deployment. Failed source or pagination validation leaves the
previous snapshots in place.
