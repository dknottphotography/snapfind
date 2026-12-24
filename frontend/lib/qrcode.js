// Minimal QR Code encoder (byte mode, error-correction level M,
// versions 1-10) written for this project so event QR codes can be
// generated entirely in the browser with no extra dependency.
// Event join URLs are short, so version 10-M (213 bytes) is plenty.
//
// qrMatrix(text) -> { size, modules } where modules[y][x] is true for
// a dark module. Quiet zone is NOT included; renderers add it.

const EC_TABLE_M = [
  null,
  { ecPerBlock: 10, groups: [[1, 16]] },
  { ecPerBlock: 16, groups: [[1, 28]] },
  { ecPerBlock: 26, groups: [[1, 44]] },
  { ecPerBlock: 18, groups: [[2, 32]] },
  { ecPerBlock: 24, groups: [[2, 43]] },
  { ecPerBlock: 16, groups: [[4, 27]] },
  { ecPerBlock: 18, groups: [[4, 31]] },
  { ecPerBlock: 22, groups: [[2, 38], [2, 39]] },
  { ecPerBlock: 22, groups: [[3, 36], [2, 37]] },
  { ecPerBlock: 26, groups: [[4, 43], [1, 44]] },
];

const ALIGNMENT_CENTERS = [
  null,
  [],
  [6, 18],
  [6, 22],
  [6, 26],
  [6, 30],
  [6, 34],
  [6, 22, 38],
  [6, 24, 42],
  [6, 26, 46],
  [6, 28, 50],
];

const REMAINDER_BITS = [0, 0, 7, 7, 7, 7, 7, 0, 0, 0, 0];

// ---- GF(256) arithmetic, primitive polynomial x^8+x^4+x^3+x^2+1 ----
const GF_EXP = new Array(512);
const GF_LOG = new Array(256);
{
  let x = 1;
  for (let i = 0; i < 255; i++) {
    GF_EXP[i] = x;
    GF_LOG[x] = i;
    x <<= 1;
    if (x & 0x100) x ^= 0x11d;
  }
  for (let i = 255; i < 512; i++) GF_EXP[i] = GF_EXP[i - 255];
}
const gfMul = (a, b) =>
  a === 0 || b === 0 ? 0 : GF_EXP[GF_LOG[a] + GF_LOG[b]];

function rsGeneratorPoly(degree) {
  let poly = [1];
  for (let i = 0; i < degree; i++) {
    const next = new Array(poly.length + 1).fill(0);
    for (let j = 0; j < poly.length; j++) {
      next[j] ^= gfMul(poly[j], GF_EXP[i]);
      next[j + 1] ^= poly[j];
    }
    poly = next;
  }
  return poly; // coefficients, lowest degree first
}

function rsErrorCorrection(data, ecLength) {
  // Polynomial long division of data*x^ecLength by the generator.
  const gen = rsGeneratorPoly(ecLength).reverse(); // highest degree first, gen[0] = 1
  const msg = [...data, ...new Array(ecLength).fill(0)];
  for (let i = 0; i < data.length; i++) {
    const coef = msg[i];
    if (coef === 0) continue;
    for (let j = 0; j <= ecLength; j++) {
      msg[i + j] ^= gfMul(gen[j], coef);
    }
  }
  return msg.slice(data.length);
}

function dataCapacityBits(version) {
  const { groups } = EC_TABLE_M[version];
  return groups.reduce((sum, [count, len]) => sum + count * len, 0) * 8;
}

function encodeDataCodewords(bytes, version) {
  const capacityBits = dataCapacityBits(version);
  const bits = [];
  const push = (value, length) => {
    for (let i = length - 1; i >= 0; i--) bits.push((value >>> i) & 1);
  };
  push(0b0100, 4); // byte mode
  push(bytes.length, version >= 10 ? 16 : 8);
  for (const b of bytes) push(b, 8);
  // Terminator + byte alignment + pad bytes 0xEC 0x11.
  const terminator = Math.min(4, capacityBits - bits.length);
  for (let i = 0; i < terminator; i++) bits.push(0);
  while (bits.length % 8 !== 0) bits.push(0);
  const codewords = [];
  for (let i = 0; i < bits.length; i += 8) {
    let cw = 0;
    for (let j = 0; j < 8; j++) cw = (cw << 1) | bits[i + j];
    codewords.push(cw);
  }
  for (let pad = 0xec; codewords.length * 8 < capacityBits; pad ^= 0xec ^ 0x11) {
    codewords.push(pad);
  }
  return codewords;
}

function interleaveWithEc(dataCodewords, version) {
  const { ecPerBlock, groups } = EC_TABLE_M[version];
  const blocks = [];
  let offset = 0;
  for (const [count, len] of groups) {
    for (let i = 0; i < count; i++) {
      const data = dataCodewords.slice(offset, offset + len);
      offset += len;
      blocks.push({ data, ec: rsErrorCorrection(data, ecPerBlock) });
    }
  }
  const result = [];
  const maxData = Math.max(...blocks.map((b) => b.data.length));
  for (let i = 0; i < maxData; i++) {
    for (const b of blocks) if (i < b.data.length) result.push(b.data[i]);
  }
  for (let i = 0; i < ecPerBlock; i++) {
    for (const b of blocks) result.push(b.ec[i]);
  }
  return result;
}

// ---- matrix construction ----
function buildMatrix(version, codewords, mask) {
  const size = version * 4 + 17;
  const modules = Array.from({ length: size }, () => new Array(size).fill(null));
  const set = (x, y, dark) => {
    if (x >= 0 && x < size && y >= 0 && y < size) modules[y][x] = dark;
  };

  // Finder patterns + separators.
  const finder = (cx, cy) => {
    for (let dy = -4; dy <= 4; dy++) {
      for (let dx = -4; dx <= 4; dx++) {
        const d = Math.max(Math.abs(dx), Math.abs(dy));
        set(cx + dx, cy + dy, d !== 2 && d !== 4);
      }
    }
  };
  finder(3, 3);
  finder(size - 4, 3);
  finder(3, size - 4);

  // Timing patterns.
  for (let i = 8; i < size - 8; i++) {
    set(i, 6, i % 2 === 0);
    set(6, i, i % 2 === 0);
  }

  // Alignment patterns (skip the three finder corners).
  const centers = ALIGNMENT_CENTERS[version];
  for (const cy of centers) {
    for (const cx of centers) {
      const corner =
        (cx === centers[0] && cy === centers[0]) ||
        (cx === centers[centers.length - 1] && cy === centers[0]) ||
        (cx === centers[0] && cy === centers[centers.length - 1]);
      if (corner && centers.length > 1) continue;
      for (let dy = -2; dy <= 2; dy++) {
        for (let dx = -2; dx <= 2; dx++) {
          set(cx + dx, cy + dy, Math.max(Math.abs(dx), Math.abs(dy)) !== 1);
        }
      }
    }
  }

  // Reserve format-information areas (filled after masking) and the
  // always-dark module.
  for (let i = 0; i < 9; i++) {
    if (modules[8][i] === null) modules[8][i] = false;
    if (modules[i][8] === null) modules[i][8] = false;
  }
  for (let i = 0; i < 8; i++) {
    if (modules[8][size - 1 - i] === null) modules[8][size - 1 - i] = false;
    if (modules[size - 1 - i][8] === null) modules[size - 1 - i][8] = false;
  }
  modules[size - 8][8] = true;

  // Reserve version-information areas for version >= 7.
  if (version >= 7) {
    for (let i = 0; i < 6; i++) {
      for (let j = 0; j < 3; j++) {
        modules[i][size - 11 + j] = false;
        modules[size - 11 + j][i] = false;
      }
    }
  }

  // Data placement: two-column zigzag from bottom-right, skipping
  // column 6, applying the mask to data modules only.
  const maskBit = (x, y) => {
    switch (mask) {
      case 0: return (x + y) % 2 === 0;
      case 1: return y % 2 === 0;
      case 2: return x % 3 === 0;
      case 3: return (x + y) % 3 === 0;
      case 4: return (Math.floor(y / 2) + Math.floor(x / 3)) % 2 === 0;
      case 5: return ((x * y) % 2) + ((x * y) % 3) === 0;
      case 6: return (((x * y) % 2) + ((x * y) % 3)) % 2 === 0;
      default: return (((x + y) % 2) + ((x * y) % 3)) % 2 === 0;
    }
  };
  const totalBits = codewords.length * 8 + REMAINDER_BITS[version];
  let bitIndex = 0;
  let upward = true;
  for (let right = size - 1; right >= 1; right -= 2) {
    if (right === 6) right = 5;
    for (let vert = 0; vert < size; vert++) {
      const y = upward ? size - 1 - vert : vert;
      for (const x of [right, right - 1]) {
        if (modules[y][x] !== null) continue;
        let bit = false;
        if (bitIndex < codewords.length * 8) {
          bit = ((codewords[bitIndex >>> 3] >>> (7 - (bitIndex & 7))) & 1) === 1;
        }
        bitIndex++;
        modules[y][x] = maskBit(x, y) ? !bit : bit;
      }
    }
    upward = !upward;
  }
  if (bitIndex !== totalBits) {
    throw new Error(`QR placement mismatch: ${bitIndex} != ${totalBits}`);
  }

  // Format information: EC level M indicator bits are 00.
  const formatData = mask; // (0b00 << 3) | mask
  let formatRem = formatData;
  for (let i = 0; i < 10; i++) {
    formatRem = (formatRem << 1) ^ (((formatRem >>> 9) & 1) * 0x537);
  }
  const formatBits = (((formatData << 10) | (formatRem & 0x3ff)) ^ 0x5412) & 0x7fff;
  const formatBit = (i) => ((formatBits >>> i) & 1) === 1;
  // First copy, around the top-left finder: bits 14..9 left-to-right
  // along row 8, bit 8 and 7 at the corner, bit 6 above it, then
  // bits 5..0 bottom-to-top along column 8.
  for (let i = 0; i <= 5; i++) modules[8][i] = formatBit(14 - i);
  modules[8][7] = formatBit(8);
  modules[8][8] = formatBit(7);
  modules[7][8] = formatBit(6);
  for (let i = 0; i <= 5; i++) modules[i][8] = formatBit(i);
  // Second copy: bits 7..0 along row 8 at the right end, bits 8..14
  // down column 8 below the always-dark module.
  for (let i = 0; i < 8; i++) modules[8][size - 8 + i] = formatBit(7 - i);
  for (let i = 0; i < 7; i++) modules[size - 7 + i][8] = formatBit(8 + i);
  modules[size - 8][8] = true;

  // Version information for version >= 7.
  if (version >= 7) {
    let rem = version;
    for (let i = 0; i < 12; i++) {
      rem = (rem << 1) ^ (((rem >>> 11) & 1) * 0x1f25);
    }
    const versionBits = (version << 12) | (rem & 0xfff);
    for (let i = 0; i < 18; i++) {
      const bit = ((versionBits >>> i) & 1) === 1;
      modules[Math.floor(i / 3)][size - 11 + (i % 3)] = bit;
      modules[size - 11 + (i % 3)][Math.floor(i / 3)] = bit;
    }
  }

  return modules;
}

// ---- mask penalty scoring (spec rules N1=3, N2=3, N3=40, N4=10) ----
function penaltyScore(modules) {
  const size = modules.length;
  let score = 0;

  const runPenalty = (line) => {
    let s = 0;
    let runColor = line[0];
    let runLength = 1;
    for (let i = 1; i < line.length; i++) {
      if (line[i] === runColor) {
        runLength++;
      } else {
        if (runLength >= 5) s += 3 + (runLength - 5);
        runColor = line[i];
        runLength = 1;
      }
    }
    if (runLength >= 5) s += 3 + (runLength - 5);
    return s;
  };

  for (let y = 0; y < size; y++) score += runPenalty(modules[y]);
  for (let x = 0; x < size; x++) {
    score += runPenalty(modules.map((row) => row[x]));
  }

  for (let y = 0; y < size - 1; y++) {
    for (let x = 0; x < size - 1; x++) {
      const c = modules[y][x];
      if (c === modules[y][x + 1] && c === modules[y + 1][x] && c === modules[y + 1][x + 1]) {
        score += 3;
      }
    }
  }

  const patternA = [true, false, true, true, true, false, true, false, false, false, false];
  const patternB = [false, false, false, false, true, false, true, true, true, false, true];
  const matchesAt = (line, start, pattern) =>
    pattern.every((v, i) => line[start + i] === v);
  for (let y = 0; y < size; y++) {
    for (let x = 0; x + 11 <= size; x++) {
      if (matchesAt(modules[y], x, patternA) || matchesAt(modules[y], x, patternB)) score += 40;
    }
  }
  for (let x = 0; x < size; x++) {
    const column = modules.map((row) => row[x]);
    for (let y = 0; y + 11 <= size; y++) {
      if (matchesAt(column, y, patternA) || matchesAt(column, y, patternB)) score += 40;
    }
  }

  const dark = modules.flat().filter(Boolean).length;
  const percent = (dark * 100) / (size * size);
  const lower = Math.floor(percent / 5) * 5;
  const upper = lower + 5;
  score +=
    Math.min(Math.abs(lower - 50) / 5, Math.abs(upper - 50) / 5) * 10;

  return score;
}

export function qrMatrix(text) {
  const bytes = Array.from(new TextEncoder().encode(text));
  let version = 0;
  for (let v = 1; v <= 10; v++) {
    const headerBits = 4 + (v >= 10 ? 16 : 8);
    if (headerBits + bytes.length * 8 <= dataCapacityBits(v)) {
      version = v;
      break;
    }
  }
  if (!version) throw new Error("Text too long for a version 10-M QR code.");

  const codewords = interleaveWithEc(encodeDataCodewords(bytes, version), version);
  let best = null;
  for (let mask = 0; mask < 8; mask++) {
    const modules = buildMatrix(version, codewords, mask);
    const score = penaltyScore(modules);
    if (!best || score < best.score) best = { modules, score, mask };
  }
  return { size: best.modules.length, modules: best.modules, version, mask: best.mask };
}

/** SVG markup string for the QR code, with a 4-module quiet zone. */
const HEX_COLOR = /^#[0-9a-fA-F]{6}$/;
export function qrSvg(text, { dark = "#171214", light = "#FFFFFF" } = {}) {
  // Colors land inside SVG markup: hex only, never raw caller strings.
  if (!HEX_COLOR.test(dark)) dark = "#171214";
  if (!HEX_COLOR.test(light)) light = "#FFFFFF";
  const { size, modules } = qrMatrix(text);
  const quiet = 4;
  const total = size + quiet * 2;
  let path = "";
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      if (modules[y][x]) path += `M${x + quiet} ${y + quiet}h1v1h-1z`;
    }
  }
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${total} ${total}"><rect width="${total}" height="${total}" fill="${light}"/><path d="${path}" fill="${dark}"/></svg>`;
}

/** PNG data URL rendered on a canvas (browser only). */
export function qrPngDataUrl(text, pixelSize = 1024) {
  const { size, modules } = qrMatrix(text);
  const quiet = 4;
  const total = size + quiet * 2;
  const scale = Math.max(1, Math.floor(pixelSize / total));
  const canvas = document.createElement("canvas");
  canvas.width = total * scale;
  canvas.height = total * scale;
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = "#FFFFFF";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.fillStyle = "#171214";
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      if (modules[y][x]) {
        ctx.fillRect((x + quiet) * scale, (y + quiet) * scale, scale, scale);
      }
    }
  }
  return canvas.toDataURL("image/png");
}
