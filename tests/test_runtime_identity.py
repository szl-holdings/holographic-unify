# SPDX-License-Identifier: Apache-2.0
"""Loopback HTTP qualification of the actual runtime handler; no external calls."""
import importlib.util
import hashlib
import os
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
def load(name, path):
    spec = importlib.util.spec_from_file_location(name,path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module
p=load('http_test_publisher',ROOT/'scripts/publish_space.py')
s=load('http_test_server',ROOT/'space/server.py')


class RuntimeHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)
        for name in p.PAYLOAD_FILES:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())
        with patch.object(p,'SPACE',self.root): self.files=p.payload('a'*40)
        (self.root/'deployment.json').write_bytes(self.files['deployment.json'])
        self.context=patch.object(s,'HERE',self.root); self.context.start()
        self.logs=patch.object(s.Handler,'log_message',lambda *_:None); self.logs.start()
        self.http=ThreadingHTTPServer(('127.0.0.1',0),s.Handler)
        self.thread=threading.Thread(target=self.http.serve_forever,daemon=True); self.thread.start()
        self.origin='http://127.0.0.1:'+str(self.http.server_port)
    def tearDown(self):
        self.http.shutdown();self.http.server_close();self.thread.join(timeout=3)
        self.logs.stop();self.context.stop();self.tmp.cleanup()
    def request(self,path,method='GET'):
        try: response=urllib.request.urlopen(urllib.request.Request(self.origin+path,method=method),timeout=3)
        except urllib.error.HTTPError as e: response=e
        with response: return response.status,response.read(),response.headers
    def test_actual_http_identity_and_manifest_match_generated_bytes(self):
        status,body,_=self.request('/deployment.json')
        self.assertEqual(status,200);self.assertEqual(body,self.files['deployment.json'])
        status,body,_=self.request('/api/build-info')
        self.assertEqual(status,200)
        info=json.loads(body)
        self.assertEqual(info['source_revision'],'a'*40)
        self.assertEqual(info['source_repository'],p.SOURCE_REPOSITORY)
        self.assertEqual(info['build'],{'state':'OBSERVED','revision':'a'*40})
        self.assertIs(info['receipt_minted'],False)
    def test_null_source_revision_never_claims_verified_http_build(self):
        data = json.loads(self.files['deployment.json'])
        data['source']['revision'] = '0' * 40
        (self.root/'deployment.json').write_bytes(p.encoded(data))
        for path in ('/api/build-info', '/deployment.json', '/readyz'):
            with self.subTest(path=path):
                status, body, _ = self.request(path)
                self.assertEqual(status, 503)
                self.assertEqual(json.loads(body)['state'], 'SOURCE_BINDING_UNAVAILABLE')

    def test_manifest_claims_must_remain_read_only_and_unevaluated(self):
        for claims in (None, {}, {"execution_authority": True, "model_quality": "NOT_EVALUATED"},
                       {"execution_authority": 0, "model_quality": "NOT_EVALUATED"},
                       {"execution_authority": False, "model_quality": "QUALIFIED"},
                       {"execution_authority": False, "model_quality": "NOT_EVALUATED", "extra": True}):
            with self.subTest(claims=claims):
                data = json.loads(self.files['deployment.json'])
                data['claims'] = claims
                (self.root/'deployment.json').write_bytes(p.encoded(data))
                for path in ('/readyz', '/deployment.json', '/api/build-info'):
                    status, body, _ = self.request(path)
                    self.assertEqual(status, 503)
                    self.assertEqual(json.loads(body)['state'], 'SOURCE_BINDING_UNAVAILABLE')

    def test_missing_and_tampered_identity_return_unavailable_not_html(self):
        (self.root/'index.html').write_text('tampered')
        status,body,_=self.request('/api/build-info')
        self.assertEqual(status,503)
        self.assertEqual(json.loads(body)['state'],'SOURCE_BINDING_UNAVAILABLE')
        status,body,_=self.request('/readyz')
        self.assertEqual(status,503)
        self.assertEqual(json.loads(body),{
            'ok':False,'ready':False,'state':'SOURCE_BINDING_UNAVAILABLE'
        })
        (self.root/'deployment.json').unlink()
        self.assertEqual(self.request('/deployment.json')[0],503)
    def test_tampered_nested_card_asset_denies_readiness(self):
        card = self.root / "assets" / "szl-card" / "mesh-receipts.svg"
        self.assertTrue(card.is_file())
        card.write_bytes(b"tampered")
        for path in ("/readyz", "/deployment.json", "/api/build-info"):
            with self.subTest(path=path):
                status, _, _ = self.request(path)
                self.assertEqual(status, 503)

    def test_head_and_unknown_routes_have_truthful_status(self):
        status,body,headers=self.request('/deployment.json','HEAD')
        self.assertEqual(status,200);self.assertEqual(body,b'')
        self.assertEqual(int(headers['Content-Length']),len(self.files['deployment.json']))
        self.assertEqual(self.request('/missing','HEAD')[0],404)
        status,body,_=self.request('/healthz')
        self.assertEqual(status,200)
        self.assertNotIn('ready',json.loads(body))
        status,body,_=self.request('/api/honesty')
        self.assertEqual(status,200)
        self.assertNotIn('ready',json.loads(body))
        status,body,_=self.request('/readyz')
        self.assertEqual(status,200)
        self.assertIs(json.loads(body)['ready'],True)

    def test_every_fixed_static_route_serves_the_published_bytes_and_mime(self):
        self.assertLessEqual({name for name, _ in s.STATIC_FILES.values()}, p.PAYLOAD_FILES)
        self.assertEqual(s.PAYLOAD_FILES, p.PAYLOAD_FILES)
        for path, (name, kind) in s.STATIC_FILES.items():
            with self.subTest(path=path):
                status, body, headers = self.request(path + '?v=local-proof')
                self.assertEqual(status, 200)
                self.assertEqual(body, self.files[name])
                self.assertEqual(headers['Content-Type'], kind)
                self.assertEqual(headers['X-Content-Type-Options'], 'nosniff')
                self.assertEqual(headers['Cache-Control'], 'no-store')
                status, body, headers = self.request(path, 'HEAD')
                self.assertEqual(status, 200)
                self.assertEqual(body, b'')
                self.assertEqual(int(headers['Content-Length']), len(self.files[name]))

    def test_static_routes_do_not_expose_source_code_or_follow_paths_and_symlinks(self):
        for path in ['/server.py', '/Dockerfile', '/README.md', '/../server.py', '/%2e%2e/server.py', '/szl-icon-32.svg/../server.py']:
            with self.subTest(path=path):
                self.assertEqual(self.request(path)[0], 404)
        asset = self.root / 'unify.css'
        asset.unlink()
        asset.symlink_to(self.root / 'server.py')
        status, body, _ = self.request('/unify.css')
        self.assertEqual(status, 503)
        self.assertEqual(json.loads(body)['state'], 'STATIC_ASSET_UNAVAILABLE')
        asset.unlink()
        self.assertEqual(self.request('/unify.css')[0], 503)


    def test_total_payload_over_publisher_budget_refuses_readiness(self):
        manifest = json.loads(self.files['deployment.json'])
        # Each item is within the publisher per-file bound, but together
        # exceed its existing 8 MiB aggregate contract.
        for name in ('unify.css', 'unify.js'):
            body = b'x' * (4 * 1024 * 1024 + 1)
            (self.root / name).write_bytes(body)
            row = next(r for r in manifest['files'] if r['path'] == name)
            row.update(bytes=len(body), sha256=hashlib.sha256(body).hexdigest())
        (self.root / 'deployment.json').write_bytes(p.encoded(manifest))
        for path in ('/readyz', '/api/build-info', '/deployment.json'):
            with self.subTest(path=path):
                status, body, _ = self.request(path)
                self.assertEqual(status, 503)
                self.assertEqual(json.loads(body)['state'], 'SOURCE_BINDING_UNAVAILABLE')
        self.assertEqual(self.request('/healthz')[0], 200)

    def test_manifest_exact_publisher_budget_boundary(self):
        total = sum(len(self.files[name]) for name in p.PAYLOAD_FILES)
        with patch.object(s, 'MAX_PAYLOAD_BYTES', total, create=True):
            self.assertEqual(self.request('/readyz')[0], 200)
        with patch.object(s, 'MAX_PAYLOAD_BYTES', total - 1, create=True):
            self.assertEqual(self.request('/readyz')[0], 503)

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'POSIX FIFO unavailable')
    def test_fifo_deployment_is_refused_without_blocking_and_health_stays_live(self):
        path = self.root / 'deployment.json'
        path.unlink()
        os.mkfifo(path)
        status, body, _ = self.request('/readyz')
        self.assertEqual(status, 503)
        self.assertEqual(json.loads(body)['state'], 'SOURCE_BINDING_UNAVAILABLE')
        self.assertEqual(self.request('/healthz')[0], 200)

    def test_symlink_nested_parent_does_not_validate(self):
        parent = self.root / 'holo'
        other = self.root / 'other'
        parent.rename(other)
        parent.symlink_to(other, target_is_directory=True)
        self.assertEqual(self.request('/readyz')[0], 503)


if __name__=='__main__': unittest.main(verbosity=2)
