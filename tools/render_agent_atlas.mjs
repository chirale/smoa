#!/usr/bin/env node
/** Render the offline agent atlas with Node.js 18+ and no dependencies.
 *
 *   node tools/render_agent_atlas.mjs
 *   node tools/render_agent_atlas.mjs --check
 *
 * Edit docs/agent-atlas-data.json and tools/agent-atlas.template.html, then
 * regenerate both committed outputs. Source order is significant: it resolves
 * eigensolver ties and determines the numbered index in the SVG preview.
 */
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {deflateSync, constants as zlibConstants} from 'node:zlib';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const SOURCE = path.join(ROOT, 'docs', 'agent-atlas-data.json');
const TEMPLATE = path.join(ROOT, 'tools', 'agent-atlas.template.html');
const HTML = path.join(ROOT, 'docs', 'agent-atlas.html');
const SVG = path.join(ROOT, 'docs', 'agent-atlas.svg');

function requireValue(condition, message) {
  if (!condition) throw new Error(message);
}

function nonempty(value) {
  return typeof value === 'string' && value.trim().length > 0;
}

function plainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function httpsUrl(value, label) {
  let url;
  try { url = new URL(value); } catch { throw new Error(`${label}: invalid URL`); }
  requireValue(url.protocol === 'https:' && url.hostname && !url.username && !url.password,
    `${label}: expected an HTTPS URL without embedded credentials`);
}

function calendarDate(value) {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
  const parsed = new Date(`${value}T00:00:00Z`);
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value ? parsed : null;
}

function isoTimestamp(value) {
  if (typeof value !== 'string') return null;
  const parts = /^(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d{1,3})?(Z|[+-]\d{2}:\d{2})$/.exec(value);
  if (!parts || !calendarDate(parts[1]) || Number(parts[2]) > 23 ||
      Number(parts[3]) > 59 || Number(parts[4]) > 59) return null;
  const parsed = new Date(value);
  return Number.isFinite(parsed.getTime()) ? parsed : null;
}

/** Use the recorded check date, never the machine clock or repository archive flag. */
export function activityStatus(activity) {
  if (!plainObject(activity)) return 'unknown';
  const checked = calendarDate(activity.checked_at), lastCommit = isoTimestamp(activity.last_commit_at);
  if (!checked || !lastCommit) return 'unknown';
  const cutoff = new Date(checked);
  cutoff.setUTCFullYear(checked.getUTCFullYear() - 1);
  // February 29 overflows into March in a non-leap year; clamp to February's last day.
  if (cutoff.getUTCMonth() !== checked.getUTCMonth()) cutoff.setUTCDate(0);
  return lastCommit.getTime() < cutoff.getTime() ? 'inactive' : 'recent';
}

function validateActivity(activity, id) {
  const label = `${id}.activity`;
  requireValue(plainObject(activity), `${label}: expected an object`);
  requireValue(calendarDate(activity.checked_at), `${label}.checked_at: expected a valid YYYY-MM-DD date`);
  requireValue(typeof activity.repository === 'string' &&
    /^[A-Za-z0-9][A-Za-z0-9_.-]*\/[A-Za-z0-9_.-]+$/.test(activity.repository),
  `${label}.repository: expected owner/name`);
  httpsUrl(activity.source_url, `${label}.source_url`);
  for (const field of ['scope_it', 'note_it', 'note']) {
    if (activity[field] !== undefined) requireValue(nonempty(activity[field]), `${label}.${field}: expected nonempty text`);
  }
  const hasNote = ['scope_it', 'note_it', 'note'].some(field => nonempty(activity[field]));
  requireValue(nonempty(activity.branch) || activity.branch === null && hasNote,
    `${label}.branch: expected a default branch, or null with a scope or note`);
  requireValue(typeof activity.archived === 'boolean' || activity.archived === null && hasNote,
    `${label}.archived: expected a boolean, or null with a scope or note`);
  if (activity.branch === null) {
    requireValue(activity.last_commit_at === null && activity.last_commit_sha === null && activity.last_commit_url === null,
      `${label}: an unknown default branch requires null commit date, SHA and URL`);
  }
  if (activity.last_commit_at === null) {
    requireValue(activity.last_commit_sha === null && activity.last_commit_url === null,
      `${label}: an unknown commit date requires null commit SHA and URL`);
    requireValue(hasNote,
      `${label}: an unknown commit date requires a scope or note`);
  } else {
    requireValue(isoTimestamp(activity.last_commit_at), `${label}.last_commit_at: expected an ISO timestamp or null`);
    requireValue(typeof activity.last_commit_sha === 'string' && /^(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})$/.test(activity.last_commit_sha),
      `${label}.last_commit_sha: expected a full commit SHA`);
    httpsUrl(activity.last_commit_url, `${label}.last_commit_url`);
  }
}

/** Fail before writing anything when the annotated source is incomplete. */
export function validateData(data) {
  requireValue(plainObject(data) && data.schema_version === 1, 'Expected schema_version 1');
  requireValue(calendarDate(data.date), 'date must be a valid YYYY-MM-DD calendar date');
  for (const field of ['weights', 'tag_labels', 'family_labels']) {
    requireValue(plainObject(data[field]) && Object.keys(data[field]).length > 0,
      `${field} must be a nonempty object`);
  }
  for (const [tag, weight] of Object.entries(data.weights)) {
    requireValue(/^[a-z][a-z0-9_-]*$/.test(tag), `Invalid tag identifier: ${tag}`);
    requireValue(Number.isFinite(weight) && weight > 0, `Weight must be positive: ${tag}`);
    requireValue(nonempty(data.tag_labels[tag]), `Missing tag label: ${tag}`);
  }
  requireValue(Number.isFinite(Object.values(data.weights).reduce((sum, weight) => sum + weight, 0)),
    'The total tag weight must be finite');
  for (const tag of Object.keys(data.tag_labels)) {
    requireValue(Object.hasOwn(data.weights, tag), `Label for unknown tag: ${tag}`);
  }
  for (const [family, label] of Object.entries(data.family_labels)) {
    requireValue(/^[a-z][a-z0-9_-]*$/.test(family) && nonempty(label), `Invalid family: ${family}`);
  }
  requireValue(Array.isArray(data.projects) && data.projects.length >= 2,
    'projects must contain at least two projects');
  const ids = new Set();
  for (const project of data.projects) {
    requireValue(plainObject(project), 'Every project must be an object');
    requireValue(typeof project.id === 'string' && /^[a-z0-9][a-z0-9_-]*$/.test(project.id),
      `Invalid project id: ${project.id}`);
    requireValue(!ids.has(project.id), `Duplicate project id: ${project.id}`);
    ids.add(project.id);
    for (const field of ['name', 'repo', 'description_it', 'caveat_it', 'snapshot']) {
      requireValue(nonempty(project[field]), `${project.id}: missing ${field}`);
    }
    httpsUrl(project.url, `${project.id}.url`);
    requireValue(Object.hasOwn(data.family_labels, project.family), `${project.id}: unknown family`);
    requireValue(Array.isArray(project.tags) && project.tags.length > 0,
      `${project.id}: tags must be nonempty`);
    requireValue(new Set(project.tags).size === project.tags.length, `${project.id}: duplicate tag`);
    for (const tag of project.tags) {
      requireValue(Object.hasOwn(data.weights, tag), `${project.id}: unknown tag ${tag}`);
    }
    requireValue(Array.isArray(project.evidence) && project.evidence.length > 0,
      `${project.id}: at least one source is required`);
    for (const source of project.evidence) {
      requireValue(plainObject(source) && nonempty(source.claim_it), `${project.id}: empty source claim`);
      httpsUrl(source.url, `${project.id}.evidence.url`);
    }
    if (project.mode !== undefined) requireValue(nonempty(project.mode), `${project.id}: empty mode`);
    if (project.stage !== undefined) {
      requireValue(Number.isInteger(project.stage) && project.stage > 0, `${project.id}: invalid stage`);
    }
    requireValue(project.x === undefined && project.y === undefined,
      `${project.id}: source coordinates are derived, not editable fields`);
    requireValue(!Object.hasOwn(project, 'activity_status'),
      `${project.id}: activity_status is derived, not an editable field`);
    if (project.activity !== undefined) validateActivity(project.activity, project.id);
  }
  return data;
}

/** Preserve the original atlas's weighted-Jaccard and classical-MDS arithmetic. */
export function buildBundle(input) {
  validateData(input);
  const {weights, tag_labels, family_labels, date} = input;
  const projects = structuredClone(input.projects);
  for (const project of projects) project.activity_status = activityStatus(project.activity);
  const n = projects.length;
  const D = projects.map(p => projects.map(q => {
    const union = [...new Set([...p.tags, ...q.tags])];
    const intersection = union.filter(t => p.tags.includes(t) && q.tags.includes(t));
    return 1 - intersection.reduce((sum, t) => sum + weights[t], 0) /
      union.reduce((sum, t) => sum + weights[t], 0);
  }));
  const squared = D.map(row => row.map(d => d * d));
  const means = squared.map(row => row.reduce((a, b) => a + b) / n);
  const grand = means.reduce((a, b) => a + b) / n;
  const matrix = squared.map((row, i) => row.map((v, j) => -.5 * (v - means[i] - means[j] + grand)));
  const vectors = Array.from({length: n}, (_, i) => Array.from({length: n}, (_, j) => +(i === j)));
  for (let iter = 0; iter < n * n * 60; iter++) {
    let p = 0, q = 1, max = 0;
    for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
      if (Math.abs(matrix[i][j]) > max) { max = Math.abs(matrix[i][j]); p = i; q = j; }
    }
    if (max < 1e-12) break;
    const phi = .5 * Math.atan2(2 * matrix[p][q], matrix[q][q] - matrix[p][p]);
    const c = Math.cos(phi), s = Math.sin(phi);
    const pp = matrix[p][p], qq = matrix[q][q], pq = matrix[p][q];
    for (let k = 0; k < n; k++) if (k !== p && k !== q) {
      const a = matrix[k][p], b = matrix[k][q];
      matrix[k][p] = matrix[p][k] = c * a - s * b;
      matrix[k][q] = matrix[q][k] = s * a + c * b;
    }
    matrix[p][p] = c * c * pp - 2 * s * c * pq + s * s * qq;
    matrix[q][q] = s * s * pp + 2 * s * c * pq + c * c * qq;
    matrix[p][q] = matrix[q][p] = 0;
    for (let k = 0; k < n; k++) {
      const a = vectors[k][p], b = vectors[k][q];
      vectors[k][p] = c * a - s * b;
      vectors[k][q] = s * a + c * b;
    }
  }
  const eigen = Array.from({length: n}, (_, i) => ({v: matrix[i][i], i})).sort((a, b) => b.v - a.v);
  let coords = projects.map((_, i) => [
    vectors[i][eigen[0].i] * Math.sqrt(Math.max(0, eigen[0].v)),
    vectors[i][eigen[1].i] * Math.sqrt(Math.max(0, eigen[1].v)),
  ]);
  // A rotation and optional reflection change orientation, never distances.
  const sIndex = projects.findIndex(p => p.id === 'smoa');
  const bIndex = projects.findIndex(p => p.id === 'bureau');
  if (sIndex >= 0 && bIndex >= 0) {
    const angle = Math.atan2(coords[bIndex][1] - coords[sIndex][1], coords[bIndex][0] - coords[sIndex][0]);
    coords = coords.map(([x, y]) => [x * Math.cos(angle) + y * Math.sin(angle), -x * Math.sin(angle) + y * Math.cos(angle)]);
  }
  const aid = projects.findIndex(p => p.id === 'aider_architect');
  if (aid >= 0 && coords[aid][1] > 0) coords = coords.map(([x, y]) => [x, -y]);
  const max = Math.max(...coords.flat().map(Math.abs)) || 1;
  projects.forEach((p, i) => {
    p.x = Number((coords[i][0] / max * .98).toFixed(5));
    p.y = Number((coords[i][1] / max * .98).toFixed(5));
  });
  const distances = Object.fromEntries(projects.map((p, i) => [p.id,
    Object.fromEntries(projects.map((q, j) => [q.id, Number(D[i][j].toFixed(6))])),
  ]));
  let dot = 0, mapNorm = 0, sourceNorm = 0;
  for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
    const d = Math.hypot(projects[i].x - projects[j].x, projects[i].y - projects[j].y);
    dot += d * D[i][j]; mapNorm += d * d; sourceNorm += D[i][j] ** 2;
  }
  const fittedScale = mapNorm ? dot / mapNorm : 0;
  let residual = 0;
  for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
    const d = Math.hypot(projects[i].x - projects[j].x, projects[i].y - projects[j].y) * fittedScale;
    residual += (d - D[i][j]) ** 2;
  }
  const tagGroups = new Map();
  for (const p of projects) {
    const key = [...p.tags].sort().join('|');
    if (!tagGroups.has(key)) tagGroups.set(key, []);
    tagGroups.get(key).push(p.id);
  }
  const projection = {
    normalizedStress: Number((sourceNorm ? Math.sqrt(residual / sourceNorm) : 0).toFixed(4)),
    coincidentGroups: [...tagGroups.values()].filter(group => group.length > 1),
  };
  return {count: n, projects, weights, tag_labels, family_labels, distances, projection,
    method: 'Classical MDS of weighted Jaccard dissimilarity; no score or measured performance', date};
}

/** JSON is inert text in the template's application/json script element. */
export function renderHtml(bundle, template) {
  for (const token of ['__COUNT__', '__DATE__', '__DATA__']) {
    requireValue(template.includes(token), `Template is missing ${token}`);
  }
  requireValue(template.split('__DATA__').length === 2, 'Template must contain __DATA__ exactly once');
  const json = JSON.stringify(bundle).replaceAll('<', '\\u003c');
  return template.replaceAll('__COUNT__', String(bundle.count)).replaceAll('__DATE__', bundle.date)
    .replace('__DATA__', () => json).replace(/\r\n/g, '\n').trimEnd() + '\n';
}

function xml(value) {
  return String(value).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&apos;'}[c]));
}

const CRC_TABLE = Uint32Array.from({length: 256}, (_, n) => {
  let c = n;
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ c >>> 1 : c >>> 1;
  return c >>> 0;
});

function pngChunk(type, data) {
  const label = Buffer.from(type, 'ascii');
  let crc = 0xffffffff;
  for (const byte of Buffer.concat([label, data])) crc = CRC_TABLE[(crc ^ byte) & 255] ^ crc >>> 8;
  const size = Buffer.alloc(4), checksum = Buffer.alloc(4);
  size.writeUInt32BE(data.length); checksum.writeUInt32BE((crc ^ 0xffffffff) >>> 0);
  return Buffer.concat([size, label, data, checksum]);
}

/** Same Gaussian field and contour bands as the offline interactive view. */
export function densityPng(projects) {
  const size = 280, sigma = .17, field = new Float32Array(size * size);
  let maximum = 0;
  for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) {
    const wx = x / (size - 1) * 2.6 - 1.3, wy = y / (size - 1) * 2.6 - 1.3;
    let value = 0;
    for (const p of projects) value += Math.exp(-((wx - p.x) ** 2 + (wy - p.y) ** 2) / (2 * sigma * sigma));
    field[y * size + x] = value; maximum = Math.max(maximum, value);
  }
  const raw = Buffer.alloc(size * (size * 3 + 1));
  const background = [255, 255, 255], ink = [68, 106, 211];
  for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) {
    const value = field[y * size + x] / maximum;
    let alpha = Math.pow(value, .72) * .58;
    if ([.14, .3, .5, .7, .9].some(t => Math.abs(value - t) < .009)) alpha += .07;
    const offset = y * (size * 3 + 1) + 1 + x * 3;
    for (let c = 0; c < 3; c++) raw[offset + c] = Math.round(background[c] * (1 - alpha) + ink[c] * alpha);
  }
  const header = Buffer.alloc(13);
  header.writeUInt32BE(size, 0); header.writeUInt32BE(size, 4); header[8] = 8; header[9] = 2;
  return Buffer.concat([
    Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), pngChunk('IHDR', header),
    pngChunk('IDAT', deflateSync(raw, {level: 9, strategy: zlibConstants.Z_FIXED})), pngChunk('IEND', Buffer.alloc(0)),
  ]);
}

/** Numbered markers preserve positions; the index keeps every name readable. */
export function renderSvg(bundle) {
  const width = 1080, mapSize = 740, mapLeft = (width - mapSize) / 2, mapTop = 118;
  const indexTop = mapTop + mapSize + 48, columns = 3, rows = Math.ceil(bundle.count / columns);
  const rowHeight = 28, footerTop = indexTop + rows * rowHeight + 28, height = footerTop + 180;
  const palette = ['#b95818', '#16815d', '#8053b8', '#b83270', '#5a6c28', '#8e4d67'];
  const families = Object.keys(bundle.family_labels);
  const colors = Object.fromEntries(families.map((key, i) => [key, palette[i % palette.length]]));
  const groups = new Map();
  const screen = p => [mapLeft + (p.x + 1.3) / 2.6 * mapSize, mapTop + (p.y + 1.3) / 2.6 * mapSize];
  for (const p of bundle.projects) {
    const key = `${p.x},${p.y}`;
    if (!groups.has(key)) groups.set(key, {number: groups.size + 1, projects: [], position: screen(p)});
    groups.get(key).projects.push(p);
  }
  const entries = [...groups.values()];
  for (const group of entries) {
    const inactiveCount = group.projects.filter(p => p.activity_status === 'inactive').length;
    group.activityStatus = inactiveCount === group.projects.length ? 'inactive' : inactiveCount ? 'mixed' : 'unmarked';
    const [x, y] = group.position;
    // Include the complete dagger glyph, its halo and the offset used by mixed groups.
    group.markerBounds = group.activityStatus === 'inactive' ? {x: x - 10, y: y - 20, w: 20, h: 31} :
      group.activityStatus === 'mixed' ? {x: x - 6, y: y - 26, w: 32, h: 34} : {x: x - 6, y: y - 6, w: 12, h: 12};
  }
  const numbering = new Map(entries.flatMap(group => group.projects.map(p => [p.id, group.number])));
  const nodeLabel = group => {
    const anchor = group.projects.find(p => p.id === 'smoa' || p.id === 'bureau');
    const number = String(group.number).padStart(2, '0');
    return anchor ? `${number} ${anchor.name}` : number;
  };
  const occupied = [];
  const placed = new Map();
  const priority = [...entries].sort((a, b) => {
    const anchor = group => group.projects.some(p => p.id === 'smoa' || p.id === 'bureau') ? 0 : 1;
    return anchor(a) - anchor(b) || a.number - b.number;
  });
  for (const group of priority) {
    const text = nodeLabel(group), labelWidth = Math.max(28, text.length * 9 + 12), labelHeight = 23;
    const [nx, ny] = group.position;
    let best = null, bestScore = Infinity;
    for (const radius of [18, 30, 44, 60, 80, 104, 132]) for (let step = 0; step < 16; step++) {
      const angle = -Math.PI / 4 + step * Math.PI / 8;
      const cx = nx + Math.cos(angle) * radius, cy = ny + Math.sin(angle) * radius;
      const box = {x: cx - labelWidth / 2, y: cy - labelHeight / 2, w: labelWidth, h: labelHeight};
      if (box.x < mapLeft - 52 || box.x + box.w > mapLeft + mapSize + 52 ||
          box.y < mapTop || box.y + box.h > mapTop + mapSize) continue;
      const overlaps = occupied.filter(b => box.x < b.x + b.w + 3 && box.x + box.w + 3 > b.x &&
        box.y < b.y + b.h + 3 && box.y + box.h + 3 > b.y).length;
      const covers = entries.filter(({markerBounds: b}) => box.x < b.x + b.w && box.x + box.w > b.x &&
        box.y < b.y + b.h && box.y + box.h > b.y).length;
      const score = overlaps * 100000 + covers * 10000 + radius * radius + step;
      if (score < bestScore) { bestScore = score; best = {box, cx, cy, text}; }
    }
    requireValue(best !== null, 'Could not place SVG label');
    occupied.push(best.box); placed.set(group.number, best);
  }
  const out = [
    `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" role="img" aria-labelledby="atlas-title atlas-desc">`,
    `<title id="atlas-title">Atlante degli agenti: ${bundle.count} progetti</title>`,
    `<desc id="atlas-desc">Mappa di affinità da tag documentati, con ${entries.length} posizioni e un indice di tutti i progetti. Il calore mostra la densità del campione, non qualità o popolarità. SMoA e Bureau sono evidenziati. Il simbolo † indica un ultimo commit del ramo predefinito risalente a oltre un anno prima della verifica, non prova abbandono. L'HTML accanto a questo file offre ricerca, zoom, schede e fonti.</desc>`,
    '<style>text{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;fill:#202939} .secondary{fill:#4b586d} .index-name{font-size:18px} a{text-decoration:none}</style>',
    `<rect width="${width}" height="${height}" fill="#ffffff"/>`,
    '<text x="40" y="42" font-size="28" font-weight="650">Atlante degli agenti</text>',
    `<text x="1040" y="41" text-anchor="end" font-size="17" class="secondary">${bundle.count} progetti · ${entries.length} posizioni · ${xml(bundle.date)}</text>`,
  ];
  let legendX = 40;
  for (const family of families) {
    const label = bundle.family_labels[family];
    out.push(`<circle cx="${legendX + 5}" cy="78" r="5" fill="${colors[family]}"/>`,
      `<text x="${legendX + 18}" y="84" font-size="16">${xml(label)}</text>`);
    legendX += 36 + label.length * 8.3;
  }
  out.push(`<image x="${mapLeft}" y="${mapTop}" width="${mapSize}" height="${mapSize}" href="data:image/png;base64,${densityPng(bundle.projects).toString('base64')}"/>`);
  for (const group of entries) {
    const [nx, ny] = group.position, label = placed.get(group.number);
    out.push(`<path d="M${nx.toFixed(2)},${ny.toFixed(2)} L${label.cx.toFixed(2)},${label.cy.toFixed(2)}" fill="none" stroke="#8a96a9" stroke-width="1"/>`);
  }
  const markerElements = [], labelElements = [], daggerElements = [];
  for (const group of entries) {
    const anchor = group.projects.find(p => p.id === 'smoa' || p.id === 'bureau');
    const p = anchor || group.projects[0], [nx, ny] = group.position;
    const groupActivity = group.activityStatus;
    const groupStart = `<g data-position="${group.number}" data-activity-status="${groupActivity}"><title>${xml(group.projects.map(item => `${item.activity_status === 'inactive' ? '† ' : ''}${item.name}`).join(' · '))}</title>`;
    const daggerStyle = `font-family:Georgia,serif;fill:${colors[p.family]}`;
    if (anchor) markerElements.push(`<circle cx="${nx.toFixed(2)}" cy="${ny.toFixed(2)}" r="11" fill="none" stroke="${colors[p.family]}" stroke-width="2"/>`);
    if (groupActivity === 'inactive') {
      daggerElements.push(groupStart,
        `<text x="${nx.toFixed(2)}" y="${(ny + 7).toFixed(2)}" text-anchor="middle" font-size="24" font-weight="700" stroke="#ffffff" stroke-width="3" stroke-linejoin="round" style="${daggerStyle}">†</text>`,
        `<text x="${nx.toFixed(2)}" y="${(ny + 7).toFixed(2)}" text-anchor="middle" font-size="24" font-weight="700" style="${daggerStyle}">†</text></g>`);
    } else {
      markerElements.push(groupStart, `<circle cx="${nx.toFixed(2)}" cy="${ny.toFixed(2)}" r="${anchor ? 6 : 4.5}" fill="${colors[p.family]}"/></g>`);
      if (groupActivity === 'mixed') daggerElements.push(`<g data-activity-symbol="${group.number}"><text x="${(nx + 8).toFixed(2)}" y="${(ny - 5).toFixed(2)}" font-size="18" font-weight="700" stroke="#ffffff" stroke-width="3" stroke-linejoin="round" style="${daggerStyle}">†</text>`,
        `<text x="${(nx + 8).toFixed(2)}" y="${(ny - 5).toFixed(2)}" font-size="18" font-weight="700" style="${daggerStyle}">†</text></g>`);
    }
    const {box, cx, cy, text} = placed.get(group.number);
    labelElements.push(`<rect x="${box.x.toFixed(2)}" y="${box.y.toFixed(2)}" width="${box.w}" height="${box.h}" rx="4" fill="#ffffff" fill-opacity=".94"/>`,
      `<text x="${cx.toFixed(2)}" y="${(cy + 6).toFixed(2)}" text-anchor="middle" font-size="${anchor ? 18 : 16}" font-weight="${anchor ? 700 : 500}">${xml(text)}</text>`);
  }
  // Daggers stay visible even when another projected point lies very close by.
  out.push(...markerElements, ...labelElements, ...daggerElements);
  out.push(`<text x="40" y="${indexTop - 15}" font-size="16" class="secondary">Indice dei progetti · lo stesso numero indica una posizione condivisa</text>`);
  bundle.projects.forEach((p, i) => {
    const col = Math.floor(i / rows), row = i % rows, x = 40 + col * 346, y = indexTop + row * rowHeight + 13;
    const number = String(numbering.get(p.id)).padStart(2, '0');
    out.push(`<g data-project="${xml(p.id)}"><text x="${x}" y="${y}" font-size="14" class="secondary">${number}</text>`,
      `<circle cx="${x + 31}" cy="${y - 6}" r="4" fill="${colors[p.family]}"/>`,
      `<a href="${xml(p.url)}"><text x="${x + 44}" y="${y}" class="index-name"${['smoa', 'bureau'].includes(p.id) ? ' font-weight="700"' : ''}>${p.activity_status === 'inactive' ? '† ' : ''}${xml(p.name)}</text></a></g>`);
  });
  out.push(`<path d="M40,${footerTop - 10}H1040" stroke="#d5dce7"/>`,
    `<text x="40" y="${footerTop + 15}" font-size="17">Vicinanza = funzioni documentate. Calore = densità del campione, non qualità né popolarità.</text>`,
    `<text x="40" y="${footerTop + 43}" font-size="15" class="secondary">MDS su distanze di Jaccard ponderate. Assi senza unità; etichette spostate, punti invariati.</text>`,
    `<text x="40" y="${footerTop + 69}" font-size="15" class="secondary">Densità gaussiana relativa (σ = 0,17). Stress della proiezione: ${bundle.projection.normalizedStress.toFixed(4).replace('.', ',')}.</text>`,
    `<text x="40" y="${footerTop + 95}" font-size="15" class="secondary">† = ultimo commit del ramo predefinito oltre un anno prima della verifica; pallino + † = gruppo misto.</text>`,
    `<text x="40" y="${footerTop + 121}" font-size="15" class="secondary">Soglia: un anno di calendario UTC. Il simbolo non prova abbandono; l'archiviazione è indipendente.</text>`,
    `<text x="40" y="${footerTop + 147}" font-size="15" class="secondary">Senza †: attività recente o dati non disponibili. Le schede HTML riportano date, fonti e ambito.</text>`,
    '</svg>');
  return out.join('\n') + '\n';
}

/** Compare all outputs before writing: --check is strictly read-only. */
export function writeOrCheck(outputs, check = false) {
  // Git can check text files out with CRLF on Windows; that is not stale data.
  const normalize = text => text.replace(/\r\n/g, '\n');
  const stale = outputs.filter(({file, content}) => !fs.existsSync(file) ||
    normalize(fs.readFileSync(file, 'utf8')) !== normalize(content));
  if (check) {
    if (stale.length) throw new Error(`Generated files are missing or stale: ${stale.map(({file}) => path.basename(file)).join(', ')}. Run node tools/render_agent_atlas.mjs`);
    return;
  }
  for (const {file, content} of stale) fs.writeFileSync(file, content, 'utf8');
}

export function main(args = process.argv.slice(2)) {
  if (args.length === 1 && ['--help', '-h'].includes(args[0])) {
    console.log('Usage: node tools/render_agent_atlas.mjs [--check]\nRequires Node.js 18+. Reads docs/agent-atlas-data.json and tools/agent-atlas.template.html.');
    return;
  }
  requireValue(args.length === 0 || args.length === 1 && args[0] === '--check', 'Unknown arguments. Use --help.');
  const source = JSON.parse(fs.readFileSync(SOURCE, 'utf8').replace(/^\uFEFF/, ''));
  const bundle = buildBundle(source);
  const outputs = [
    {file: HTML, content: renderHtml(bundle, fs.readFileSync(TEMPLATE, 'utf8'))},
    {file: SVG, content: renderSvg(bundle)},
  ];
  writeOrCheck(outputs, args[0] === '--check');
  console.log(`${args[0] === '--check' ? 'Checked' : 'Rendered'} ${bundle.count} projects: docs/agent-atlas.html, docs/agent-atlas.svg`);
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try { main(); } catch (error) { console.error(`Agent atlas: ${error.message}`); process.exitCode = 1; }
}
