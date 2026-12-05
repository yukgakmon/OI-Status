# SPDX-License-Identifier: GPL-3.0-only
"""Durable private capture staging and restart recovery for Library.capture()."""

import hashlib
import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path

from .core import now, uid


class CaptureRecovery:
    def __init__(self, library):
        self.library = library
        self.db = library.db
        self.stage_root = library.home / '.capture-stage'

    def start(self, trigger):
        batch_id = uid()
        self.db.execute(
            "INSERT INTO pc_capture_batch(id,trigger_kind,state,created_at) VALUES (?,?,?,?)",
            (batch_id, trigger, 'collecting', now()))
        self.db.commit()
        return batch_id

    def stage(self, batch_id, data, payload):
        job_id = uid()
        folder = self.stage_root / batch_id
        folder.mkdir(parents=True, exist_ok=True)
        final = folder / (job_id + '.bin')
        temporary = folder / (job_id + '.tmp')
        with temporary.open('xb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(final)
        digest = hashlib.sha256(data).hexdigest()
        self.db.execute(
            "INSERT INTO pc_capture_job VALUES (?,?,?,?,?)",
            (job_id, batch_id, json.dumps(payload, ensure_ascii=False), str(final), digest))
        self.db.commit()
        return job_id

    def set_baseline_roots(self, batch_id, root_ids):
        self.db.execute("UPDATE pc_capture_batch SET baseline_roots_json=? WHERE id=?",
                        (json.dumps(root_ids), batch_id))
        self.db.commit()

    def recover(self):
        restored = 0
        for batch in self.db.execute(
                "SELECT id FROM pc_capture_batch WHERE state<>'completed' ORDER BY created_at,id").fetchall():
            restored += self.finish(batch['id'])
        if self.stage_root.is_dir():
            for folder in self.stage_root.iterdir():
                if not folder.is_dir():
                    continue
                batch = self.db.execute("SELECT state FROM pc_capture_batch WHERE id=?",
                                        (folder.name,)).fetchone()
                if batch and batch['state'] == 'completed':
                    self._clean_stage(folder.name)
        return restored

    def finish(self, batch_id):
        batch = self.db.execute("SELECT * FROM pc_capture_batch WHERE id=?", (batch_id,)).fetchone()
        if batch['state'] == 'completed':
            self._clean_stage(batch_id)
            return 0
        jobs = self.db.execute(
            "SELECT * FROM pc_capture_job WHERE batch_id=? ORDER BY rowid", (batch_id,)).fetchall()
        if not jobs:
            with self.db:
                self.db.execute("UPDATE pc_capture_batch SET state='completed' WHERE id=?", (batch_id,))
            self._clean_stage(batch_id)
            return 0
        for job in jobs:
            stage = Path(job['stage_path'])
            if not stage.is_file() or self._file_sha(stage) != job['sha256']:
                raise OSError(f"수집 임시 사본이 없어 복구를 멈췄습니다: {job['id']}")
        oid = batch['commit_oid'] or self._find_commit(batch_id)
        if oid:
            try:
                self._check_commit(oid, jobs)
            except OSError:
                # A prior version may have committed only the non-ignored jobs.
                # Complete the batch from its durable staged bytes without
                # rewriting that earlier commit or asking for the source files.
                oid = self._commit_staged_jobs(batch, jobs)
                self._check_commit(oid, jobs)
        else:
            oid = self._commit_staged_jobs(batch, jobs)
            self._check_commit(oid, jobs)
        self.db.execute("UPDATE pc_capture_batch SET state='committed',commit_oid=? WHERE id=?",
                        (oid, batch_id))
        self.db.commit()
        self._finalize(batch, jobs, oid)
        self._clean_stage(batch_id)
        return len(jobs)

    def _commit_staged_jobs(self, batch, jobs):
        for job in jobs:
            payload = json.loads(job['payload_json'])
            target = self.library.repo / payload['repo_path']
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(job['stage_path'], target)
        # The private originals repository captures app-selected files even when
        # an imported .gitignore or a global ignore rule matches them.
        self.library.git('add', '--all', '--force')
        if self.library.git('diff', '--cached', '--name-only'):
            self.library.git('commit', '-m',
                             f"{batch['trigger_kind']}: capture {len(jobs)} changed files [oi-capture:{batch['id']}]")
        return self.library.git('rev-parse', 'HEAD')

    def _find_commit(self, batch_id):
        # The normal Git branch keeps a commit reachable even when SQLite has not advanced.
        found = self.library.git('log', '--all', '--format=%H',
                                 '--grep=' + f'oi-capture:{batch_id}')
        return found.splitlines()[0] if found else None

    def _check_commit(self, oid, jobs):
        command = ['git', '-c', f'safe.directory={self.library.repo.as_posix()}']
        listing = subprocess.run(command + ['ls-tree', '-r', '-z', oid],
                                 cwd=self.library.repo, capture_output=True, check=True,
                                 creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout
        blobs = {}
        for entry in listing.split(b'\0'):
            if entry:
                metadata, path = entry.split(b'\t', 1)
                mode, kind, blob = metadata.decode('ascii').split()
                if kind == 'blob':
                    blobs[path.decode('utf-8')] = blob
        with subprocess.Popen(command + ['cat-file', '--batch'], cwd=self.library.repo,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as process:
            for job in jobs:
                rel = json.loads(job['payload_json'])['repo_path']
                blob = blobs.get(rel)
                if not blob:
                    raise OSError(f"Git 버전에서 수집 파일을 찾을 수 없습니다: {rel}")
                process.stdin.write((blob + '\n').encode('ascii'))
                process.stdin.flush()
                header = process.stdout.readline().split()
                if len(header) != 3 or header[0].decode('ascii') != blob or header[1] != b'blob':
                    raise OSError(f"Git blob을 읽을 수 없습니다: {rel}")
                remaining = int(header[2])
                digest = hashlib.sha256()
                while remaining:
                    block = process.stdout.read(min(1024 * 1024, remaining))
                    if not block:
                        raise OSError(f"Git blob이 중간에 끊겼습니다: {rel}")
                    digest.update(block)
                    remaining -= len(block)
                if process.stdout.read(1) != b'\n' or digest.hexdigest() != job['sha256']:
                    raise OSError(f"Git 버전과 수집 임시 사본이 다릅니다: {rel}")
            process.stdin.close()
            if process.wait():
                raise OSError(process.stderr.read().decode(errors='replace'))

    @staticmethod
    def _file_sha(path):
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(block)
        return digest.hexdigest()

    def _finalize(self, batch, jobs, oid):
        existing = self.db.execute("SELECT id FROM git_capture WHERE commit_oid=?", (oid,)).fetchone()
        cid = existing['id'] if existing else uid()
        with self.db:
            if not existing:
                self.db.execute(
                    "INSERT INTO git_capture(id,device_id,trigger_kind,commit_oid,state,started_at,finished_at) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (cid, self.library.device, batch['trigger_kind'], oid, 'committed', now(), now()))
            for job in jobs:
                payload = json.loads(job['payload_json'])
                rid, eid, fid = payload['record_id'], payload['event_id'], payload['file_id']
                name, path = payload['name'], payload['path']
                if payload['new_file']:
                    lid = payload['location_id']
                    self.db.execute(
                        "INSERT INTO file_item(id,original_name,first_seen_at,last_seen_at) VALUES (?,?,?,?)",
                        (fid, name, now(), now()))
                    self.db.execute(
                        "INSERT INTO file_location(id,file_item_id,device_id,location,first_seen_at,last_seen_at) "
                        "VALUES (?,?,?,?,?,?)", (lid, fid, self.library.device, path, now(), now()))
                    self.db.execute("INSERT INTO source_membership VALUES (?,?,?)",
                                    (payload['root_id'], lid, now()))
                body = f"{'기준 상태 등록' if payload['baseline'] else '파일 수정' if payload['old_exists'] else '새 파일 발견'}: {name}"
                self.db.execute(
                    "INSERT INTO record(id,title,body,state,created_by,created_at,updated_at) "
                    "VALUES (?,?,?,?,?,?,?)", (rid, name, body, 'draft', 'ai', now(), now()))
                kind = 'manual' if payload['baseline'] else 'changed' if payload['old_exists'] else 'created'
                self.db.execute(
                    "INSERT INTO activity_event(id,device_id,file_item_id,kind,occurred_at,detected_at) "
                    "VALUES (?,?,?,?,?,?)", (eid, self.library.device, fid, kind, now(), now()))
                self.db.execute("INSERT INTO record_evidence(record_id,activity_event_id,added_at) VALUES (?,?,?)",
                                (rid, eid, now()))
                if payload.get('workspace_id'):
                    self.db.execute(
                        "INSERT INTO para_link(id,record_id,para_space_id,reason,state,created_by) "
                        "VALUES (?,?,?,?,'confirmed','user')",
                        (uid(), rid, payload['workspace_id'], 'Project 작업 폴더에서 수집'))
                    if payload.get('origin_id'):
                        self.db.execute(
                            "INSERT INTO record_relation(id,from_record_id,to_record_id,relation_type,reason,state) "
                            "VALUES (?,?,?,?,?,'confirmed')",
                            (uid(), rid, payload['origin_id'], 'derived_from',
                             '이 버전에서 복사해 작업을 시작함'))
                from .file_history import add_capture_node
                add_capture_node(self.db,fid,rid)
                self.db.execute(
                    "INSERT INTO pc_snapshot VALUES (?,?,?,?,?) ON CONFLICT(path) DO UPDATE SET "
                    "sha=excluded.sha,record_id=excluded.record_id",
                    (path, payload['root_id'], job['sha256'], rid, payload['repo_path']))
                self.db.execute("INSERT INTO pc_pending(record_id,state) VALUES (?,?)",
                                (rid, 'baseline' if payload['baseline'] else 'pending'))
                self.db.execute("INSERT INTO pc_setting VALUES (?,?)",
                                ('source:' + rid, json.dumps({
                                    'path': path, 'repo_path': payload['repo_path'],
                                    'sha': job['sha256'], 'commit': oid,
                                    'modified_ns': payload.get('modified_ns')}, ensure_ascii=False)))
                self.db.execute("INSERT INTO git_capture_event VALUES (?,?,?)",
                                (cid, eid, payload['repo_path']))
            from .work_records import WorkRecords, AGENT_LOG_DIR
            work=WorkRecords(self.library)
            # All ordinary evidence is registered before agent logs can refer to it.
            payloads=[json.loads(job['payload_json']) for job in jobs]
            for payload in sorted(payloads,key=lambda p: Path(p['path']).parent.name==AGENT_LOG_DIR):
                if not payload['baseline']:
                    work.sync_record(payload['record_id'])
            for root_id in json.loads(batch['baseline_roots_json']):
                self.db.execute("INSERT OR REPLACE INTO pc_setting VALUES (?,?)",
                                ('baseline:' + root_id, 'yes'))
            self.db.execute("UPDATE pc_capture_batch SET state='completed',commit_oid=? WHERE id=?",
                            (oid, batch['id']))

    def _clean_stage(self, batch_id):
        folder = self.stage_root / batch_id
        if not folder.is_dir():
            return
        for path in folder.iterdir():
            if path.is_file() and path.suffix in {'.bin', '.tmp'}:
                try:
                    uuid.UUID(path.stem)
                except ValueError:
                    continue
                path.unlink()
        try:
            folder.rmdir()
        except OSError:
            pass
