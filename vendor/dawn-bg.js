/*
 * Background driver for "alpine dawn" by @bas3line (https://ascii.rest/alpine-dawn/).
 * Piece source: ./alpine-dawn.js — MIT, Copyright (c) 2026 bas3line.
 * Full license text: ./LICENSE-ascii.rest.txt
 *
 * Only the piece module is used; the ascii.rest runtime is NOT bundled (it pulls
 * a 240-piece loader table). This driver renders the piece's ordered-dithered
 * halftone dots onto a transparent canvas using the piece's own palette, so the
 * snow/rock/mist/water colour separation survives. Dots are drawn as squares
 * rather than glyphs: visually equivalent to " ·•●" at this cell size, but
 * several times cheaper than 20,000 fillText calls per frame.
 */
import alpineDawn, { meta } from "./alpine-dawn.js";

const host = document.getElementById("dawnArt");
const toggle = document.getElementById("dawnToggle");
const stage = document.getElementById("dawn");

if (host) {
    const W = meta.cols, H = meta.rows, N = W * H;
    const CELL = 6;
    const PAL = meta.palette;
    const STEPS = { " ": 0, "\u00b7": 1, "\u2022": 2, "\u25cf": 3 };
    const SIZES = [0, 1.6, 3.2, 5.2];

    const canvas = document.createElement("canvas");
    canvas.width = W * CELL;
    canvas.height = H * CELL;
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", "alpine dawn: animated ascii mountain lake at sunrise");
    host.appendChild(canvas);
    const ctx = canvas.getContext("2d");

    const frame = alpineDawn();
    const color = new Uint8Array(N);
    const reduce = window.matchMedia &&
        window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const FPS = 8;
    let start = performance.now();
    let last = 0;
    let playing = !reduce;
    let visible = true;

    function draw(t) {
        const text = frame(t, { color });
        const rows = text.split("\n");
        ctx.clearRect(0, 0, canvas.width, canvas.height);
        let ink = "";
        for (let r = 0; r < H; r++) {
            const line = rows[r];
            const y = r * CELL;
            for (let x = 0; x < W; x++) {
                const step = STEPS[line[x]];
                if (!step) continue;
                const c = PAL[color[r * W + x]];
                if (c !== ink) { ctx.fillStyle = c; ink = c; }
                const size = SIZES[step], off = (CELL - size) / 2;
                ctx.fillRect(x * CELL + off, y + off, size, size);
            }
        }
    }

    function loop(now) {
        requestAnimationFrame(loop);
        if (!playing || !visible) return;
        const t = (now - start) / 1000;
        if (t - last < 1 / FPS) return;
        last = t;
        draw(t);
    }

    draw(0);
    requestAnimationFrame(loop);

    if (toggle) {
        function sync() {
            toggle.textContent = playing ? "暂停画面" : "继续画面";
            toggle.setAttribute("aria-pressed", String(playing));
        }
        sync();
        toggle.addEventListener("click", () => {
            playing = !playing;
            if (playing) start = performance.now() - last * 1000;
            sync();
        });
    }

    if ("IntersectionObserver" in window && stage) {
        new IntersectionObserver((entries) => {
            visible = entries[0].isIntersecting;
        }, { threshold: 0 }).observe(stage);
    }
}
