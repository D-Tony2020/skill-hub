// Policy gate v2: the machine check that replaces every human review (Dean 2026-11-30).
// Outcomes are all automatic:
//   merge             every rule passes
//   needs-reviewer    a guardrail path changed; merges once an independent reviewer agent
//                     (not the author) has approved the PR head
//   reject            anything else; the author fixes it. Nothing escalates to a person.
// Pure functions so they can be unit-tested; cli.mjs `policy` wires them to git, the GitHub API and the filesystem.
import fs from 'node:fs';
import path from 'node:path';
import { reportStatus } from '../../skills/skill-qa/scripts/qa.mjs';
import { readIntent } from '../../skills/skill-intent/scripts/intent.mjs';

export const POLICY_FILE = path.join('.github', 'hub-policy.json');

export function loadPolicy(root) {
  const p = JSON.parse(fs.readFileSync(path.join(root, POLICY_FILE), 'utf8'));
  return {
    autoMergeAuthors: p.autoMergeAuthors ?? [],
    reviewerAgents: p.reviewerAgents ?? [],
    guardrailPaths: p.guardrailPaths ?? p.humanOnlyPaths ?? [],
    agentApprover: p.agentApprover ?? 'hub-agent',
    autoExceptionRules: p.autoExceptionRules ?? [],
    minExceptionReason: p.minExceptionReason ?? 40,
    auditLog: p.auditLog ?? 'audit/decisions.jsonl',
    auditFields: p.auditFields ?? ['ts', 'actor', 'action', 'target', 'rule', 'evidence', 'rollback'],
  };
}

// skills/<name>/... -> <name>; everything else is "non-skill" and checked against guardrailPaths.
export function changedSkills(files) {
  const skills = new Set();
  const other = [];
  for (const f of files) {
    const m = f.match(/^skills\/([^/]+)\//);
    if (m) skills.add(m[1]); else other.push(f);
  }
  return { skills: [...skills].sort(), other };
}

export const globToRe = (g) => new RegExp(`^${g.replace(/[.+^${}()|[\]\\]/g, '\\$&').replace(/\*\*/g, '\u0000').replace(/\*/g, '[^/]*').replace(/\u0000/g, '.*')}$`);

// A scan exception is valid when a person signed it (legacy) or the agent approver signed it
// for a rule the policy lets agents approve, with a real reason. Unknown rules fail closed.
export function checkException(e, policy) {
  const where = `exception ${e.gate}/${e.rule ?? '?'} on ${e.file ?? '?'}`;
  if (!e.approved_by) return `${where} has no approved_by`;
  if (e.approved_by !== policy.agentApprover) return null;
  if (!policy.autoExceptionRules.includes(e.rule)) return `${where} is approved by ${e.approved_by} but ${e.rule} is not in autoExceptionRules; fix the code instead`;
  if ((e.reason ?? '').trim().length < policy.minExceptionReason) return `${where} needs a reason of at least ${policy.minExceptionReason} characters`;
  return null;
}

// One skill. `skill` is a loaded skill (lib.loadSkill); `baseVersion` is its version on the base branch (null if new).
export function checkSkill(skill, { baseVersion, contentChanged, policy }) {
  const problems = [];
  if (skill.status !== 'published') return { name: skill.dirName, status: skill.status, problems, note: 'not published: no gate' };
  const mirror = !!skill.hub?.upstream;
  if (!mirror) {
    const intent = readIntent(skill.dir);
    if (intent.state !== 'aligned') problems.push(`INTENT.md is ${intent.state}, must be aligned`);
    else if (!intent.proceed) problems.push(`INTENT.md scope ${intent.scope} is not for the Hub`);
  }
  const qa = reportStatus(skill.dir);
  if (qa.state !== 'pass') problems.push(`QA_REPORT.md is ${qa.state === 'not-pass' ? `verdict ${qa.meta?.verdict}` : qa.state}, must be a current "include"`);
  const excFile = path.join(skill.dir, 'qa-exceptions.json');
  if (fs.existsSync(excFile)) {
    let list = [];
    try { list = JSON.parse(fs.readFileSync(excFile, 'utf8')); } catch { problems.push('qa-exceptions.json is not valid JSON'); }
    for (const e of Array.isArray(list) ? list : []) {
      const p = checkException(e, policy);
      if (p) problems.push(p);
    }
  }
  if (contentChanged && baseVersion && baseVersion === skill.version) problems.push(`content changed but version is still ${skill.version}; run hub bump`);
  return { name: skill.dirName, status: skill.status, version: skill.version, problems };
}

// The audit log is append-only: the base content must be an exact prefix of the head content,
// and every new line must be a JSON object carrying the required fields.
export function checkAuditLog(baseText, headText, fields) {
  const problems = [];
  if (baseText == null) baseText = '';
  if (headText == null) return baseText ? ['audit log was deleted'] : [];
  if (!headText.startsWith(baseText)) return ['audit log was rewritten: existing lines may only be appended to, never edited or removed'];
  const added = headText.slice(baseText.length).split('\n').filter((l) => l.trim());
  added.forEach((line, i) => {
    let o;
    try { o = JSON.parse(line); } catch { problems.push(`audit log new line ${i + 1} is not JSON`); return; }
    const missing = fields.filter((f) => o[f] == null || o[f] === '');
    if (missing.length) problems.push(`audit log new line ${i + 1} is missing ${missing.join(', ')}`);
  });
  return problems;
}

// approvers: logins whose latest review on the PR head is APPROVED.
export function evaluate({ files, author, approvers = [], policy, skills, baseVersions, contentChangedFor, audit = null }) {
  const { skills: touched, other } = changedSkills(files);
  const results = touched.map((name) => {
    const s = skills.find((x) => x.dirName === name);
    if (!s) return { name, status: 'removed', problems: [] };
    return checkSkill(s, { baseVersion: baseVersions[name] ?? null, contentChanged: contentChangedFor(name), policy });
  });
  const rejects = [];
  const waits = [];
  if (!policy.autoMergeAuthors.includes(author) && !policy.reviewerAgents.includes(author)) rejects.push(`author ${author || '(unknown)'} is not in autoMergeAuthors`);
  for (const r of results) for (const p of r.problems) rejects.push(`${r.name}: ${p}`);
  if (audit) for (const p of audit) rejects.push(p);
  const res = policy.guardrailPaths.map(globToRe);
  const guarded = other.filter((f) => res.some((r) => r.test(f)));
  let reviewedBy = null;
  if (guarded.length) {
    reviewedBy = approvers.find((a) => policy.reviewerAgents.includes(a) && a !== author) ?? null;
    if (!reviewedBy) waits.push(`touches guardrail paths (${guarded.join(', ')}): waiting for an approval from a reviewer agent (${policy.reviewerAgents.join(', ') || 'none configured'}) who is not the author`);
  }
  const outcome = rejects.length ? 'reject' : waits.length ? 'needs-reviewer' : 'merge';
  return { outcome, autoMerge: outcome === 'merge', blockers: [...rejects, ...waits], rejects, waits, guarded, reviewedBy, skills: results, other };
}
