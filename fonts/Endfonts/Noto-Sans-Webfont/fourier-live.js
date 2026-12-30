/* Canvas renderer for the editable layers of the four glyph animation phases. */
window.FourierWebLive = (() => {
  const tau = 2 * Math.PI;
  const sequences = new Map([
    ["h0-h2-h3", ["h0", "h2", "h3"]],
    ["h1-h2-h3", ["h1", "h2", "h3"]],
    ["h0-h2", ["h0", "h2"]],
    ["h1-h2", ["h1", "h2"]],
    ["h0-h3", ["h0", "h3"]],
    ["h1-h3", ["h1", "h3"]],
    ["h2", ["h2"]],
  ]);
  const geometry = new Map();
  const pending = new Map();
  const clamp = value => Math.max(0, Math.min(1, value));
  const smooth = value => { const t = clamp(value); return t * t * (3 - 2 * t); };

  function prepareContour([points, coefficients]) {
    const samples = [];
    let length = 0;
    for (let i = 0; i < points.length; i += 2) {
      const [x, y] = [points[i], points[i + 1]];
      const previous = samples.at(-1);
      const step = previous ? Math.hypot(x - previous.x, y - previous.y) : 0;
      if (previous && !step) continue;
      length += step;
      samples.push({ x, y, length, phase: i / (points.length - 2) });
    }
    const path = new Path2D();
    path.moveTo(samples[0].x, samples[0].y);
    for (const { x, y } of samples.slice(1)) path.lineTo(x, y);
    path.closePath();
    return { samples, length, path, coefficients };
  }

  function register(name, data) {
    const paths = data.fill.map(member => {
      const path = new Path2D();
      for (const curve of member) {
        path.moveTo(curve[0], curve[1]);
        for (let point = 0; point < curve.length; point += 8) {
          path.bezierCurveTo(...curve.slice(point + 2, point + 8));
        }
        path.closePath();
      }
      return path;
    });
    const contours = data.contours.map(prepareContour);
    const points = contours.flatMap(contour => contour.samples);
    const minX = Math.min(...points.map(point => point.x));
    const maxX = Math.max(...points.map(point => point.x));
    const minY = Math.min(...points.map(point => point.y));
    const maxY = Math.max(...points.map(point => point.y));
    let offset = 0;
    const groups = data.groups.map(count => {
      const group = contours.slice(offset, offset + count);
      offset += count;
      return group;
    });
    geometry.set(name, { ...data, paths, contours, groups, bounds: [minX, minY, maxX, maxY] });
  }

  function load(name, base) {
    if (geometry.has(name)) return Promise.resolve(geometry.get(name));
    if (!pending.has(name)) {
      pending.set(name, new Promise((resolve, reject) => {
        const script = document.createElement("script");
        const done = () => {
          script.remove();
          if (geometry.has(name)) resolve(geometry.get(name));
          else reject(new Error("Live-Geometrie für dieses Zeichen fehlt."));
        };
        script.src = new URL("WebLive/" + name, base);
        script.onload = script.onerror = done;
        document.head.append(script);
      }).finally(() => pending.delete(name)));
    }
    return pending.get(name);
  }

  function onContour(contour, distance) {
    const samples = contour.samples;
    if (distance <= 0) return { ...samples[0], upper: 1 };
    let lo = 1;
    let hi = samples.length - 1;
    while (lo < hi) {
      const mid = Math.floor((lo + hi) / 2);
      if (samples[mid].length < distance) lo = mid + 1;
      else hi = mid;
    }
    const a = samples[lo - 1];
    const b = samples[lo];
    const t = clamp((distance - a.length) / (b.length - a.length));
    return { x: a.x + t * (b.x - a.x), y: a.y + t * (b.y - a.y),
      phase: a.phase + t * (b.phase - a.phase), upper: lo };
  }

  const totalLength = contours => contours.reduce((length, contour) => length + contour.length, 0);

  function position(contours, progress) {
    let remaining = clamp(progress) * totalLength(contours);
    const last = contours.at(-1);
    for (const contour of contours) {
      if (remaining <= contour.length || contour === last) {
        return { ...onContour(contour, remaining), contour };
      }
      remaining -= contour.length;
    }
  }

  function stroke(ctx, data, progress, color, opacity) {
    if (!progress || !opacity) return;
    ctx.strokeStyle = color;
    ctx.globalAlpha = opacity;
    for (const contours of data.groups) {
      let remaining = progress * totalLength(contours);
      for (const contour of contours) {
        if (remaining <= 0) break;
        if (remaining >= contour.length) {
          ctx.stroke(contour.path);
        } else {
          const point = onContour(contour, remaining);
          const samples = contour.samples;
          ctx.beginPath();
          ctx.moveTo(samples[0].x, samples[0].y);
          for (let i = 1; i < point.upper; i++) ctx.lineTo(samples[i].x, samples[i].y);
          ctx.lineTo(point.x, point.y);
          ctx.stroke();
        }
        remaining -= contour.length;
      }
    }
  }

  function channels(color) {
    const number = Number.parseInt(color.slice(1), 16);
    return [number >> 16, (number >> 8) & 255, number & 255];
  }

  function tint(first, second, mix, light) {
    return `rgb(${first.map((value, i) => Math.round((value * (1 - mix) + second[i] * mix) * light)).join(" ")})`;
  }

  function fill(ctx, data, style, progress, display) {
    const [a, b] = [channels(style.fillColor), channels(style.gradientColor)];
    const pulse = (1 - Math.cos(2 * tau * progress)) / 2;
    const effect = style.fillEffect;
    const steps = effect === "steps";
    const build = steps ? Math.floor(progress * 4) / 4 : progress;
    let light = display ? .965 - pulse * .06 : build * .965;
    if (effect === "pulse") light = Math.max(0, light - (display ? .30 * pulse : .20 * Math.sin(tau * progress) ** 2));
    if (steps && display) light = .965 - Math.floor(pulse * 3) * .025;
    const effectWeight = style.fillStrength / 100;
    light = (1 - effectWeight) * .965 + effectWeight * light;
    ctx.globalAlpha = !display && build > 0 ? .92 * (1 - effectWeight + effectWeight * (.16 + .84 * build)) : .92;
    const strength = style.gradientStrength / 100;
    ctx.fillStyle = tint(a, b, 0, light);
    if (style.gradientMode === "linear" && strength) {
      const [x0, y0, x1, y1] = data.bounds;
      const angle = Number(style.gradientDirection) * Math.PI / 180;
      const [dx, dy] = [Math.cos(angle), Math.sin(angle)];
      const spread = (Math.abs(dx) * (x1 - x0) + Math.abs(dy) * (y1 - y0)) / 2;
      if (spread > 0) {
        const [mx, my] = [(x0 + x1) / 2, (y0 + y1) / 2];
        const gradient = ctx.createLinearGradient(mx - spread * dx, my - spread * dy, mx + spread * dx, my + spread * dy);
        gradient.addColorStop(0, tint(a, b, 0, light));
        gradient.addColorStop(1, tint(a, b, strength, light));
        ctx.fillStyle = gradient;
      }
    }
    if (style.gradientMode === "animated") {
      const change = display ? Math.abs(2 * ((2 * progress) % 1) - 1) : progress;
      ctx.fillStyle = tint(a, b, strength * (style.gradientCurve === "smooth" ? smooth(change) : change), light);
    }
    for (const path of data.paths) ctx.fill(path);
  }

  function pearls(ctx, contours, style, p, radius, display) {
    const brightness = style.pearlBrightness / 100 * (display ? 1 : Math.min(1, 8 * p));
    const movement = p * (display ? style.pearlLaps : 1);
    for (let i = 0; i < style.pearlCount && brightness > 0; i++) {
      const { x, y } = position(contours, (movement + i / style.pearlCount) % 1);
      const rgb = channels(style.pearlColors[i] || style.pearlColor).join(" ");
      const glow = ctx.createRadialGradient(x, y, 0, x, y, radius);
      for (const [stop, alpha] of [[0, 1], [.25, .96], [.45, .55], [.68, .15], [1, 0]]) {
        glow.addColorStop(stop, `rgb(${rgb} / ${alpha * brightness})`);
      }
      ctx.fillStyle = glow;
      ctx.globalAlpha = 1;
      ctx.beginPath();
      ctx.arc(x, y, radius, 0, tau);
      ctx.fill();
    }
  }

  function circles(ctx, groups, profile, progress, width, opacity = 1) {
    if (!profile.visible || !profile.count || !profile.opacity || !opacity) return;
    ctx.lineWidth = width;
    for (const group of groups) {
      const point = position(group, progress);
      const [[, x, y], ...components] = point.contour.coefficients;
      let [cx, cy] = [x, y];
      for (const [i, [frequency, re, im]] of components.slice(0, profile.count).entries()) {
        const a = tau * point.phase * frequency;
        const radius = Math.hypot(re, im);
        const dx = re * Math.cos(a) - im * Math.sin(a);
        const dy = re * Math.sin(a) + im * Math.cos(a);
        if (radius > width / 4) {
          ctx.strokeStyle = profile.colors[i] || profile.color;
          ctx.globalAlpha = profile.opacity / 100 * opacity;
          ctx.beginPath();
          ctx.arc(cx, cy, radius, 0, tau);
          ctx.stroke();
          ctx.globalAlpha *= .7;
          ctx.beginPath();
          ctx.moveTo(cx, cy);
          ctx.lineTo(cx + dx, cy + dy);
          ctx.stroke();
        }
        cx += dx;
        cy += dy;
      }
    }
  }

  function frameAt(style, playback, now) {
    if (playback?.start == null) return null;
    const elapsed = Math.max(0, (now - playback.start) / 1000);
    const mode = playback.mode;
    const selected = sequences.get(style.sequence) ?? sequences.get("h0-h2-h3");
    const sequence = mode === "in" ? selected.filter(key => key !== "h3") : mode === "out" ? ["h3"] :
      style.phase === "all" ? selected : [style.phase];
    const parts = sequence.map(key => ({ key, duration: mode === "out" ? style.fadeOut : style.duration[key] }));
    const total = parts.reduce((sum, part) => sum + part.duration, 0);
    const last = parts.at(-1);
    const result = (part, position, opacity, done = false) => ({
      ...part, position, progress: part.duration ? clamp(position / part.duration) : 1, opacity, done,
    });
    let local = elapsed;
    if (mode === "in" && last.key === "h2") {
      const intro = total - last.duration;
      if (elapsed >= intro) local = intro + (elapsed - intro) % last.duration;
    } else if (mode === "normal" && style.repeat) {
      local = elapsed % total;
    } else if (elapsed >= total) {
      return result(last, last.duration, last.key === "h3" ? 0 : 1, true);
    }
    let position = local;
    for (const part of parts) {
      if (position >= part.duration) {
        position -= part.duration;
        continue;
      }
      let opacity = 1;
      if (mode === "in" && style.fadeIn) opacity = clamp(elapsed / style.fadeIn);
      if (mode === "normal" && (part.key === "h0" || part.key === "h1") && style.fadeIn) {
        opacity = clamp(position / Math.min(style.fadeIn, part.duration));
      }
      if (part.key === "h3" && style.fadeOut) {
        opacity = clamp((part.duration - position) / Math.min(style.fadeOut, part.duration));
      }
      return result(part, position, opacity);
    }
    return result(last, last.duration, last.key === "h3" ? 0 : 1, true);
  }

  function draw(track, style, frame) {
    const { data, canvas, ctx, scale, padding, ratio, layout } = track.live;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    const native = frame && track.glyph.phases[frame.key]?.duration;
    track.tile.style.opacity = native ? frame.opacity : 0;
    if (!native || !frame.opacity) return;
    const part = { key: frame.key, native, elapsed: frame.progress * native };

    const [sx, sy, tx, ty] = data.maps[layout];
    ctx.setTransform(sx * scale * ratio, 0, 0, sy * scale * ratio,
      (tx * scale + padding) * ratio, (ty * scale + padding) * ratio);
    const pixel = 1 / (Math.abs(sx) * scale);
    const lineWidth = Math.max(data.stroke, .6 * pixel);
    ctx.lineWidth = lineWidth;
    ctx.lineCap = ctx.lineJoin = "round";

    if (part.key === "h0") {
      const lead = Math.max(.1, part.native - data.drawTime - .65);
      const progress = clamp((part.elapsed - lead) / data.drawTime);
      const alpha = smooth(part.elapsed / .65);
      const finish = smooth((part.elapsed - lead - data.drawTime) / .65);
      if (style.showTrace && progress) stroke(ctx, data, progress, style.outlineColor, .96);
      const isLead = part.elapsed < lead;
      const pointProgress = isLead ? smooth(part.elapsed / lead) : progress;
      const groups = isLead ? data.groups.map(group => [group[0]]) : data.groups;
      circles(ctx, groups, style.fourier.h0, pointProgress, .65 * pixel, alpha * (1 - finish));
      if (style.showPointer && alpha > finish) {
        ctx.globalAlpha = alpha * (1 - finish);
        ctx.fillStyle = style.pearlColor;
        for (const group of groups) {
          const { x, y } = position(group, pointProgress);
          ctx.beginPath();
          ctx.arc(x, y, 1.2 * pixel, 0, tau);
          ctx.fill();
        }
      }
      return;
    }

    const display = part.key === "h2";
    const length = data.drawTime + data.outlineTime;
    const buildTime = part.key === "h3" ? length * (1 - part.elapsed / part.native) : length * part.elapsed / part.native;
    const tracing = !display && buildTime < data.outlineTime;
    const p = display ? part.elapsed / part.native : tracing ? clamp(buildTime / data.outlineTime) :
      clamp((buildTime - data.outlineTime) / data.drawTime);
    if (style.showFill && !tracing) fill(ctx, data, style, p, display);
    if (style.showOutline) stroke(ctx, data, tracing ? 1/60 + p * (59/60) : 1,
      style.outlineColor, display ? .8 : .96 - .16 * (tracing ? 0 : p));
    if (style.showPearls && !tracing) {
      const radius = Math.max(1.05, style.pearlSize * .45 * scale) * pixel;
      pearls(ctx, data.contours, style, p, radius, display);
    }
    circles(ctx, data.groups, style.fourier[part.key], p, .65 * pixel);
  }

  async function attach(track, character, base, layout, active) {
    const name = `U+${character.codePointAt(0).toString(16).toUpperCase().padStart(4, "0")}.js`;
    const data = await load(name, base);
    if (!active() || !track.tile.isConnected) return;
    const scale = track.video.width / track.glyph.width_px;
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    const padding = 12;
    const canvas = document.createElement("canvas");
    const width = track.video.width + 2 * padding;
    const height = track.video.height + 2 * padding;
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    canvas.style.width = `${width}px`;
    canvas.style.height = `${height}px`;
    canvas.style.inset = `-${padding}px auto auto -${padding}px`;
    canvas.setAttribute("aria-hidden", "true");
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("Canvas ist in diesem Browser nicht verfügbar.");
    track.video.pause();
    track.video.removeAttribute("src");
    track.video.load();
    track.video.remove();
    track.tile.style.backgroundImage = "none";
    track.tile.classList.add("live-track");
    track.tile.append(canvas);
    track.live = { data, canvas, ctx, scale, padding, ratio, layout };
  }

  return { register, attach, draw, frameAt };
})();
