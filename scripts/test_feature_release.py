"""Regression tests for isolated feature releases; no production operations."""
import argparse
from contextlib import ExitStack
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('feature_release', ROOT / 'deploy/release.py')
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)


class FeatureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.old = self.root / 'old'; self.old.mkdir()
        self.cfg = r.load_config(ROOT / 'deploy/release.conf.example')
        self.cfg.update(RELEASE_SCOPE=r.RELEASE_SCOPE_FEATURE, FEATURE_MODULE='ai_chat',
                        CURRENT_LINK=str(self.root / 'current'), RELEASES_DIR=str(self.root / 'releases'),
                        SYSTEMD_UNIT_DIR=str(self.root / 'units'), ENV_FILE=str(self.root/'production.env'), STARTUP_SETTLE_SECONDS='0')
        (self.root/'production.env').write_text('FREE_AI_API_KEY=fixture-only\n')
        (self.root / 'current').symlink_to(self.old, target_is_directory=True)
        self.archive = self.root / 'advisor24-feature-test.zip'
        self.checksum = self.root / 'hash'

    def bundle(self, extra=None, omit=None):
        files = {name: '# fixture\n' for name in r.FEATURE_RELEASE_MODULES['ai_chat']['required_files']}
        # ai_chat feature now ships apps/web/main.py and observability support files;
        # give main.py a real FastAPI creation line so integration-point logic applies.
        files['apps/web/main.py'] = 'from fastapi import FastAPI\napp = FastAPI()\n'
        files['release-manifest.json'] = json.dumps({'protocol':r.PROTOCOL_VERSION, 'version':'advisor24-feature-test',
                                                   'scope':r.RELEASE_SCOPE_FEATURE, 'feature_module':'ai_chat'})
        if omit: files.pop(omit)
        files.update(extra or {})
        with zipfile.ZipFile(self.archive, 'w') as z:
            for name, content in files.items(): z.writestr(name, content)
        self.checksum.write_text(hashlib.sha256(self.archive.read_bytes()).hexdigest())
        return files

    def test_allowlist_valid_and_required_web_template(self):
        self.bundle()
        self.assertEqual(r.validate_archive(self.archive,self.checksum,r.RELEASE_SCOPE_FEATURE,'ai_chat')['version'],'advisor24-feature-test')
        self.bundle(omit='deploy/advisor24-web@.service')
        with self.assertRaisesRegex(r.ReleaseError,'incomplete'):
            r.validate_archive(self.archive,self.checksum,r.RELEASE_SCOPE_FEATURE,'ai_chat')

    def test_unrelated_archive_file_rejected(self):
        self.bundle({'bot/main.py':'unrelated'})
        with self.assertRaisesRegex(r.ReleaseError,'allowlist'):
            r.validate_archive(self.archive,self.checksum,r.RELEASE_SCOPE_FEATURE,'ai_chat')

    def test_builder_matches_python_allowlist(self):
        output = self.root / 'advisor24-build-test.zip'
        result = subprocess.run(['powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-File',str(ROOT/'scripts/build_release.ps1'),
                                 '-ProjectRoot',str(ROOT),'-OutputPath',str(output),'-Version','advisor24-build-test',
                                 '-Scope','FEATURE_RELEASE','-FeatureModule','ai_chat'],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        with zipfile.ZipFile(output) as z:
            self.assertEqual(set(z.namelist()),set(r.FEATURE_RELEASE_MODULES['ai_chat']['required_files'])|{'release-manifest.json'})

    def test_feature_discovers_only_web_unit(self):
        self.assertEqual(list(r.unit_templates(self.cfg)),['advisor24-web@.service'])
        self.assertEqual(r._service_units(self.cfg),[self.cfg['WEB_UNIT']])

    def test_feature_dropin_gate_is_web_only_and_still_rejects_web_override(self):
        with patch.object(r, '_systemd_properties', return_value={}) as inspect:
            r.assert_dropins_clear(self.cfg)
        self.assertEqual([call.args[1] for call in inspect.call_args_list], [self.cfg['WEB_UNIT']])
        with patch.object(r, '_systemd_properties', return_value={'DropInPaths':'unreviewed.conf'}):
            with self.assertRaisesRegex(r.ReleaseError, 'unreviewed drop-ins'):
                r.assert_dropins_clear(self.cfg)

    def test_only_explicitly_reviewed_exact_scripted_dropin_is_accepted(self):
        import stat
        from types import SimpleNamespace
        path = Path(self.cfg['SYSTEMD_UNIT_DIR']) / (self.cfg['WEB_UNIT'] + '.d') / '99-ai-chat-scripted.conf'
        path.parent.mkdir(parents=True)
        path.write_text('[Service]\nEnvironment=AI_CHAT_SCRIPTED_FLOW_ENABLED=1\n')
        approved = r.sha256(path)
        cfg = {**self.cfg, 'REVIEWED_WEB_DROPIN_SHA256': approved}
        with patch.object(r, '_systemd_properties', return_value={'DropInPaths':str(path)}), patch.object(Path, 'stat', return_value=SimpleNamespace(st_mode=stat.S_IFREG | 0o644, st_uid=0)):
            r.assert_dropins_clear(cfg)
            for overrides in ({'REVIEWED_WEB_DROPIN_SHA256':''}, {'REVIEWED_WEB_DROPIN_SHA256':'0'*64}, {'RELEASE_SCOPE':r.RELEASE_SCOPE_FULL}):
                with self.subTest(overrides=overrides), self.assertRaises(r.ReleaseError):
                    r.assert_dropins_clear({**cfg, **overrides})
            path.write_text('[Service]\nEnvironment=AI_CHAT_SCRIPTED_FLOW_ENABLED=0\n')
            with self.assertRaises(r.ReleaseError):
                r.assert_dropins_clear(cfg)
        with patch.object(r, '_systemd_properties', return_value={'DropInPaths':str(path)+' /unexpected.conf'}):
            with self.assertRaises(r.ReleaseError):
                r.assert_dropins_clear(cfg)

    def test_missing_provider_key_and_ephemeral_database_block(self):
        env=Path(self.cfg['ENV_FILE'])
        env.write_text('')
        with self.assertRaisesRegex(r.ReleaseError,'FREE_AI_API_KEY'):
            r.validate_feature_environment(self.cfg)
        env.write_text('FREE_AI_API_KEY=fixture\nAI_CHAT_DB_PATH=/tmp/ephemeral/chat.db\n')
        with self.assertRaisesRegex(r.ReleaseError,'persistent'):
            r.validate_feature_environment(self.cfg)

    def test_feature_https_health_is_not_skipped(self):
        class Response:
            status=200
            def __init__(self,url):
                self.headers={'Content-Type':'application/json' if url.endswith('/health') else 'text/html' if url.endswith('/ai-chat') else 'text/javascript' if url.endswith('.js') else 'text/css'}
                self.body=b'{"ok":true}' if url.endswith('/health') else b'asset'
            def read(self,*args): return self.body
            def __enter__(self): return self
            def __exit__(self,*args): pass
        seen=[]
        opener=Mock()
        opener.open.side_effect=lambda request,**kw: seen.append(request.full_url) or Response(request.full_url)
        with patch.object(r,'run_command'),patch.object(r,'_systemd_properties',return_value={'MainPID':'123','NRestarts':'0'}),patch.object(r,'build_opener',return_value=opener):
            r.service_health(self.cfg,scope=r.RELEASE_SCOPE_FEATURE,feature_module='ai_chat')
        self.assertEqual(len(seen),4)
        self.assertTrue(any(url.endswith('/ai-chat') for url in seen))

    def test_feature_stop_never_touches_worker_or_timer(self):
        with patch.object(r,'run_command') as run, patch.object(r.subprocess,'run',return_value=Mock(returncode=3)), \
             patch.object(r,'_systemd_properties',return_value={'MainPID':'0','ActiveState':'inactive'}):
            r.stop_units(self.cfg)
        self.assertEqual([c.args[2] for c in run.call_args_list],[['systemctl','stop',self.cfg['WEB_UNIT']]])

    def test_feature_install_preserves_existing_unit_bytes(self):
        fragment=self.root/'existing.service'; fragment.write_text('operator reviewed configuration')
        candidate=self.root/'candidate'; (candidate/'deploy').mkdir(parents=True)
        (candidate/'deploy/advisor24-web@.service').write_text('different packaged template')
        with patch.object(r,'run_command') as run, patch.object(r,'_systemd_properties',return_value={'FragmentPath':str(fragment)}):
            r.install_units(self.cfg,candidate)
        run.assert_not_called()
        self.assertEqual(fragment.read_text(),'operator reviewed configuration')

    def test_full_install_still_requires_all_templates(self):
        full={**self.cfg,'RELEASE_SCOPE':r.RELEASE_SCOPE_FULL, 'AI_CHAT_REPORTER_REQUIRED':'1', 'AI_CHAT_VISIT_REQUIRED':'1'}
        self.assertEqual(len(r.unit_templates(full)),7)
        with self.assertRaisesRegex(r.ReleaseError,'template missing'):
            r.install_units(full,self.old)

    def test_timer_started_before_full_health(self):
        events=[]
        def run(cfg,label,args,**kwargs): events.append(label)
        def health(cfg,**kwargs):
            if kwargs['require_running']:
                self.assertIn('start-refresh-timer',events)
            events.append('health')
        with patch.object(r,'_restart_baseline',return_value={}),patch.object(r,'run_command',side_effect=run),patch.object(r,'service_health',side_effect=health):
            r.start_and_verify(self.cfg,r.RELEASE_SCOPE_FULL)

    def test_feature_start_and_health_are_web_only(self):
        with patch.object(r,'_restart_baseline',return_value={}),patch.object(r,'run_command') as run,patch.object(r,'service_health') as health:
            r.start_and_verify(self.cfg,r.RELEASE_SCOPE_FEATURE,'ai_chat')
        self.assertEqual([c.args[2] for c in run.call_args_list],[['systemctl','start',self.cfg['WEB_UNIT']]])
        self.assertTrue(all(not c.kwargs['check_runtime'] for c in health.call_args_list))

    def test_rollback_restores_timer_before_verifying(self):
        events=[]
        states={self.cfg['WEB_UNIT']:True,self.cfg['REFRESH_TIMER']:True}
        def run(cfg,label,args): events.append(args)
        def health(*args,**kwargs): self.assertIn(['systemctl','start',self.cfg['REFRESH_TIMER']],events)
        with patch.object(r,'run_command',side_effect=run),patch.object(r,'service_health',side_effect=health),patch.object(r,'_systemd_properties',return_value={'ActiveState':'active'}):
            r.restore_runtime(self.cfg,states,r.RELEASE_SCOPE_FULL,'')

    def test_rollback_preserves_previously_inactive_timer(self):
        with patch.object(r,'run_command') as run,patch.object(r,'service_health') as health,patch.object(r,'_systemd_properties',return_value={'ActiveState':'inactive'}):
            r.restore_runtime(self.cfg,{self.cfg['REFRESH_TIMER']:False},r.RELEASE_SCOPE_FULL,'')
        self.assertEqual(health.call_args.args[0]['ENABLE_LINK_REFRESH'],'0')
        self.assertEqual(run.call_args.args[2][1],'stop')

    def test_feature_overlay_keeps_unrelated_production_code(self):
        self.bundle()
        (self.old/'apps/web').mkdir(parents=True)
        (self.old/'apps/web/main.py').write_text('app = FastAPI(title="production")\n# production routes\n')
        (self.old/'requirements.txt').write_text('existing-package==1\n')
        (self.old/'worker.py').write_bytes(b'unchanged-production-worker')
        with patch.object(r,'link_storage'),patch.object(r,'chown_tree'),patch.object(r,'seal_release'),patch.object(r,'run_command'),patch.object(r,'command_output',return_value='[{"name":"existing-package","version":"1"}]'):
            dest,manifest,_=r.prepare_release(self.cfg,self.archive,self.checksum.read_text(),r.RELEASE_SCOPE_FEATURE,'ai_chat')
        self.assertEqual((dest/'worker.py').read_bytes(),b'unchanged-production-worker')
        self.assertIn('app.include_router(ai_chat_router)',(dest/'apps/web/main.py').read_text())
        self.assertEqual((dest/'requirements.txt').read_text(),'existing-package==1\n-r requirements-ai-chat.txt\n')
        self.assertEqual(manifest['baseline_release'],'old')
        self.assertEqual((dest/'requirements-production.lock').read_text(),'existing-package==1\n')

    def test_original_and_rollback_errors_both_reported(self):
        self.bundle()
        candidate=self.root/'new';candidate.mkdir()
        backup=self.root/'backup';backup.mkdir()
        args=argparse.Namespace(archive=str(self.archive),sha256=str(self.checksum),release_scope=r.RELEASE_SCOPE_FEATURE,feature_module='ai_chat',apply_migrations=False)
        with ExitStack() as stack:
            for name in ['validate_storage','validate_feature_environment','assert_legacy_units_stopped','assert_dropins_clear','assert_units_backable','refresh_automated_evidence','run_preflight','stop_units','restore_units','atomic_switch']:
                stack.enter_context(patch.object(r,name))
            stack.enter_context(patch.object(r,'prepare_release',return_value=(candidate,{'version':'new'},candidate/'.venv')))
            stack.enter_context(patch.object(r,'runtime_snapshot',return_value={self.cfg['WEB_UNIT']:True}))
            stack.enter_context(patch.object(r,'backup',return_value=backup))
            stack.enter_context(patch.object(r,'install_units',side_effect=r.ReleaseError('original-template-failure')))
            stack.enter_context(patch.object(r,'restore_runtime',side_effect=r.ReleaseError('rollback-health-failure')))
            with self.assertRaises(r.ReleaseError) as caught: r._deploy_locked(args,self.cfg)
        self.assertIn('original-template-failure',str(caught.exception))
        self.assertIn('rollback-health-failure',str(caught.exception))

    def test_critical_stop_units_are_web_and_reporter(self):
        self.assertEqual(r.CRITICAL_STOP_UNITS, ('WEB_UNIT', 'REPORTER_UNIT'))

    def test_non_critical_and_critical_partition_affected_units(self):
        self.cfg['FEATURE_MODULE'] = 'ai_chat_crm'
        affected = r._service_units(self.cfg)
        non_critical = r._non_critical_units(self.cfg)
        critical = r._critical_units(self.cfg)
        self.assertEqual(set(non_critical) | set(critical), set(affected))
        self.assertFalse(set(non_critical) & set(critical))
        self.assertEqual(critical, [self.cfg['WEB_UNIT'], self.cfg['REPORTER_UNIT']])
        self.assertNotIn(self.cfg['WEB_UNIT'], non_critical)

    def test_stop_units_subset_only_stops_requested_units(self):
        self.cfg['FEATURE_MODULE'] = 'ai_chat_crm'
        subset = r._non_critical_units(self.cfg)
        with patch.object(r, 'run_command') as run, \
             patch.object(r, 'subprocess') as subproc, \
             patch.object(r, '_systemd_properties', return_value={'LoadState': 'loaded', 'MainPID': '0', 'ActiveState': 'inactive'}):
            subproc.run.return_value = subprocess.CompletedProcess([], 3)
            r.stop_units(self.cfg, units=subset)
        labels = [call.args[1] for call in run.call_args_list]
        self.assertEqual(len(labels), len(subset))
        self.assertTrue(all(label.startswith('stop-') for label in labels))
        for unit in subset:
            self.assertIn(unit, [call.args[2][2] for call in run.call_args_list])

    def test_feature_release_web_stop_happens_after_backup_and_install(self):
        self.bundle()
        candidate = self.root / 'new'; candidate.mkdir()
        backup = self.root / 'backup'; backup.mkdir()
        args = argparse.Namespace(archive=str(self.archive), sha256=str(self.checksum),
                                  release_scope=r.RELEASE_SCOPE_FEATURE, feature_module='ai_chat',
                                  apply_migrations=False, migration_approval='')
        labels = []
        def record(_config, label, _args, **_kwargs):
            labels.append(label)
        with ExitStack() as stack:
            for name in ['validate_storage', 'validate_feature_environment', 'assert_legacy_units_stopped',
                         'assert_dropins_clear', 'assert_units_backable', 'refresh_automated_evidence',
                         'run_preflight', 'restore_units', 'backup_storage',
                         'service_health', 'restore_runtime']:
                stack.enter_context(patch.object(r, name))
            stack.enter_context(patch.object(r, 'atomic_switch', side_effect=lambda *a, **k: labels.append('atomic_switch')))
            stack.enter_context(patch.object(r, 'run_command', side_effect=record))
            stack.enter_context(patch.object(r, 'command_output', return_value=''))
            subproc_patch = patch.object(r, 'subprocess')
            subproc = stack.enter_context(subproc_patch)
            subproc.run.return_value = subprocess.CompletedProcess([], 3)
            stack.enter_context(patch.object(r, '_systemd_properties', return_value={'LoadState': 'loaded', 'MainPID': '0', 'ActiveState': 'inactive'}))
            stack.enter_context(patch.object(r, 'prepare_release', return_value=(candidate, {'version': 'new'}, candidate / '.venv')))
            stack.enter_context(patch.object(r, 'runtime_snapshot', return_value={self.cfg['WEB_UNIT']: True}))
            stack.enter_context(patch.object(r, 'backup', side_effect=lambda *a, **k: labels.append('backup') or backup))
            stack.enter_context(patch.object(r, 'install_units', side_effect=lambda *a, **k: labels.append('install-units')))
            stack.enter_context(patch.object(r, 'start_and_verify', side_effect=lambda *a, **k: labels.append('start-and-verify')))
            r._deploy_locked(args, self.cfg)
        stop_web = labels.index('stop-' + self.cfg['WEB_UNIT'])
        postgres_backup = labels.index('backup')
        install = labels.index('install-units')
        switch = labels.index('atomic_switch')
        start = labels.index('start-and-verify')
        self.assertLess(postgres_backup, stop_web)
        self.assertLess(install, stop_web)
        self.assertLess(stop_web, switch)
        self.assertLess(switch, start)

    def test_feature_backup_failure_does_not_create_outage(self):
        self.bundle()
        candidate = self.root / 'new'; candidate.mkdir()
        args = argparse.Namespace(archive=str(self.archive), sha256=str(self.checksum),
                                  release_scope=r.RELEASE_SCOPE_FEATURE, feature_module='ai_chat',
                                  apply_migrations=False, migration_approval='')
        labels = []
        def record(_config, label, _args, **_kwargs):
            labels.append(label)
        with ExitStack() as stack:
            for name in ['validate_storage', 'validate_feature_environment', 'assert_legacy_units_stopped',
                         'assert_dropins_clear', 'assert_units_backable', 'refresh_automated_evidence',
                         'run_preflight', 'runtime_snapshot']:
                stack.enter_context(patch.object(r, name))
            stack.enter_context(patch.object(r, 'prepare_release', return_value=(candidate, {'version': 'new'}, candidate / '.venv')))
            stack.enter_context(patch.object(r, 'run_command', side_effect=record))
            stack.enter_context(patch.object(r, 'backup', side_effect=r.ReleaseError('backup-failure')))
            with self.assertRaises(r.ReleaseError):
                r._deploy_locked(args, self.cfg)
        self.assertEqual([x for x in labels if x.startswith('stop-') or x.startswith('install-')], [])


if __name__=='__main__': unittest.main(verbosity=2)
