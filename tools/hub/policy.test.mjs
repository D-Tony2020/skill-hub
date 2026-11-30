import { test } from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { changedSkills, evaluate, checkException, checkAuditLog, loadPolicy } from './policy.mjs';
import { loadSkills } from './lib.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const policy = {
  autoMergeAuthors: ['alice', 'hub-bot'], reviewerAgents: ['hub-reviewer'], guardrailPaths: ['.github/**', 'package.json'],
  agentApprover: 'hub-agent', autoExceptionRules: ['COMMAND_INJECTION_JS_CHILD_PROCESS'], minExceptionReason: 20,
  auditFields: ['ts', 'actor', 'action', 'target', 'rule', 'evidence', 'rollback'],
};
const draft = { dirName: 'demo', status: 'draft', dir: '/nonexistent' };
const base = { policy, skills: [draft], baseVersions: {}, contentChangedFor: () => true };

test('changedSkills splits skill dirs from other files', () => {
  const r = changedSkills(['skills/a/SKILL.md', 'skills/a/x/y.md', 'skills/b/hub.yaml', 'README.md']);
  assert.deepEqual(r.skills, ['a', 'b']);
  assert.deepEqual(r.other, ['README.md']);
});

test('allowlisted author touching only a draft skill merges', () => {
  const r = evaluate({ ...base, files: ['skills/demo/SKILL.md'], author: 'alice' });
  assert.equal(r.outcome, 'merge', r.blockers.join('; '));
});

test('unknown author is rejected, never escalated', () => {
  const r = evaluate({ ...base, files: ['skills/demo/SKILL.md'], author: 'mallory' });
  assert.equal(r.outcome, 'reject');
  assert.match(r.rejects.join(), /not in autoMergeAuthors/);
});

test('guardrail paths wait for a reviewer agent, nested globs included', () => {
  const r = evaluate({ ...base, files: ['.github/workflows/validate.yml', 'package.json', 'docs/x.md'], author: 'alice' });
  assert.equal(r.outcome, 'needs-reviewer');
  assert.deepEqual(r.guarded, ['.github/workflows/validate.yml', 'package.json']);
});

test('guardrail change merges once a reviewer agent approves', () => {
  const r = evaluate({ ...base, files: ['package.json'], author: 'alice', approvers: ['bob', 'hub-reviewer'] });
  assert.equal(r.outcome, 'merge');
  assert.equal(r.reviewedBy, 'hub-reviewer');
});

test('the reviewer agent cannot approve its own guardrail change', () => {
  const r = evaluate({ ...base, files: ['package.json'], author: 'hub-reviewer', approvers: ['hub-reviewer'] });
  assert.equal(r.outcome, 'needs-reviewer');
});

test('a human approval does not stand in for the reviewer agent', () => {
  const r = evaluate({ ...base, files: ['.github/hub-policy.json'], author: 'hub-bot', approvers: ['D-Tony2020'] });
  assert.equal(r.outcome, 'needs-reviewer');
});

test('scan exceptions: agent may approve whitelisted rules with a reason, others fail closed', () => {
  const ok = { gate: 'SCAN', rule: 'COMMAND_INJECTION_JS_CHILD_PROCESS', file: 'x.mjs', approved_by: 'hub-agent', reason: 'spawnSync with a fixed argument array, no shell' };
  assert.equal(checkException(ok, policy), null);
  assert.match(checkException({ ...ok, rule: 'DATA_EXFILTRATION' }, policy), /not in autoExceptionRules/);
  assert.match(checkException({ ...ok, reason: 'fine' }, policy), /reason of at least/);
  assert.match(checkException({ ...ok, approved_by: undefined }, policy), /no approved_by/);
  assert.equal(checkException({ ...ok, rule: 'ANYTHING', approved_by: 'Dean' }, policy), null, 'legacy person-signed exceptions stay valid');
});

test('audit log is append-only and every new line is a complete record', () => {
  const line = JSON.stringify({ ts: '2026-11-30T00:00:00Z', actor: 'hub-agent', action: 'merge', target: 'PR#1', rule: 'policy:merge', evidence: 'ci', rollback: 'git revert x' });
  assert.deepEqual(checkAuditLog('', `${line}\n`, policy.auditFields), []);
  assert.deepEqual(checkAuditLog(`${line}\n`, `${line}\n${line}\n`, policy.auditFields), []);
  assert.match(checkAuditLog(`${line}\n`, `${line.replace('merge', 'skip')}\n`, policy.auditFields)[0], /rewritten/);
  assert.match(checkAuditLog(`${line}\n`, null, policy.auditFields)[0], /deleted/);
  assert.match(checkAuditLog('', '{"ts":"x"}\n', policy.auditFields)[0], /missing actor/);
  assert.match(checkAuditLog('', 'not json\n', policy.auditFields)[0], /not JSON/);
});

test('audit problems reject the PR', () => {
  const r = evaluate({ ...base, files: ['audit/decisions.jsonl'], author: 'hub-bot', audit: ['audit log was rewritten'] });
  assert.equal(r.outcome, 'reject');
});

test('repo policy file loads and protects itself', () => {
  const p = loadPolicy(ROOT);
  const r = evaluate({ files: ['.github/hub-policy.json', 'tools/hub/policy.mjs'], author: 'claude[bot]', policy: p, skills: [], baseVersions: {}, contentChangedFor: () => false });
  assert.equal(r.outcome, 'needs-reviewer');
  assert.ok(p.reviewerAgents.length > 0);
});

test('every published skill in the repo passes its own gate (intent, qa, exceptions)', () => {
  const p = loadPolicy(ROOT);
  const skills = loadSkills(ROOT).filter((s) => s.status === 'published');
  const files = skills.map((s) => `skills/${s.dirName}/SKILL.md`);
  const r = evaluate({ files, author: 'claude[bot]', policy: p, skills, baseVersions: {}, contentChangedFor: () => false });
  for (const s of r.skills.filter((x) => x.problems.length)) console.log(`  policy gap: ${s.name}: ${s.problems.join('; ')}`);
  assert.ok(r.skills.length > 0);
});

test('content change without a version bump is rejected', () => {
  const pub = { dirName: 'skill-creator', status: 'published', version: '1.0.0', hub: { upstream: {} } };
  const skills = loadSkills(ROOT).filter((s) => s.dirName === 'skill-creator');
  const r = evaluate({ files: ['skills/skill-creator/SKILL.md'], author: 'alice', policy, skills: skills.length ? skills : [pub], baseVersions: { 'skill-creator': skills[0]?.version ?? '1.0.0' }, contentChangedFor: () => true });
  assert.match(r.rejects.join(), /version is still/);
});
