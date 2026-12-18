import React, { useEffect, useRef } from "react";

const PALETTES = {
  light: [
    { r: 5, g: 150, b: 105 },    // Emerald Leaf
    { r: 16, g: 185, b: 129 },   // Fresh Mint
    { r: 101, g: 163, b: 13 },   // Meadow Lime
    { r: 13, g: 148, b: 136 },   // Forest Teal
    { r: 202, g: 138, b: 4 },    // Warm Sunlight
  ],
  dark: [
    { r: 56, g: 189, b: 248 },   // Electric Sky Blue
    { r: 96, g: 165, b: 250 },   // Cosmic Blue
    { r: 129, g: 140, b: 248 },  // Indigo Glow
    { r: 34, g: 211, b: 238 },   // Cyan Ice
    { r: 186, g: 230, b: 253 },  // Starlight Blue
  ],
};

function rgba(c, a) {
  return `rgba(${c.r}, ${c.g}, ${c.b}, ${a})`;
}

export default function SnowBackground({
  resolvedTheme = "light",
  effectMode = "aurora-snow",
}) {
  const canvasRef = useRef(null);

  useEffect(() => {
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return undefined;
    const canvas = canvasRef.current;
    if (!canvas) return undefined;
    const ctx = canvas.getContext("2d");
    if (!ctx) return undefined;

    let animId;
    let width = (canvas.width = window.innerWidth);
    let height = (canvas.height = window.innerHeight);

    const isDark = resolvedTheme === "dark";
    const palette = isDark ? PALETTES.dark : PALETTES.light;
    const isLight = !isDark;

    const pointer = { x: -9999, y: -9999 };
    const handleMouseMove = (e) => {
      pointer.x = e.clientX;
      pointer.y = e.clientY;
    };
    const handleMouseLeave = () => {
      pointer.x = -9999;
      pointer.y = -9999;
    };
    const handleResize = () => {
      width = canvas.width = window.innerWidth;
      height = canvas.height = window.innerHeight;
    };

    window.addEventListener("mousemove", handleMouseMove, { passive: true });
    window.addEventListener("mouseleave", handleMouseLeave);
    window.addEventListener("resize", handleResize);

    const baseCount =
      effectMode === "orbs"
        ? 26
        : effectMode === "constellation"
        ? 64
        : Math.min(115, Math.max(55, Math.floor((width * height) / 15000)));

    const particles = Array.from({ length: baseCount }, (_, i) => {
      const color = palette[i % palette.length];
      const depth = 0.45 + Math.random() * 0.85;
      return {
        x: Math.random() * width,
        y: Math.random() * height,
        depth,
        radius:
          effectMode === "orbs"
            ? 24 + Math.random() * 48
            : (1.7 + Math.random() * 2.8) * depth,
        vx: (Math.random() - 0.5) * 0.65 * depth,
        vy:
          effectMode === "orbs"
            ? -(0.22 + Math.random() * 0.45)
            : effectMode === "constellation"
            ? (Math.random() - 0.5) * 0.65
            : (0.4 + Math.random() * 1.05) * depth,
        phase: Math.random() * Math.PI * 2,
        twinkleSpeed: 0.015 + Math.random() * 0.024,
        swayAmp: 0.45 + Math.random() * 0.9,
        color,
      };
    });

    const shootingStars = [];
    let nextStarTimer = 70;

    const spawnShootingStar = () => {
      const color = palette[Math.floor(Math.random() * palette.length)];
      const startX = Math.random() * width * 0.85;
      const startY = Math.random() * height * 0.35;
      const speed = 7.5 + Math.random() * 5.5;
      const angle = Math.PI / 4 + (Math.random() - 0.5) * 0.2;
      shootingStars.push({
        x: startX,
        y: startY,
        vx: Math.cos(angle) * speed,
        vy: Math.sin(angle) * speed,
        length: 85 + Math.random() * 75,
        life: 1,
        decay: 0.018 + Math.random() * 0.012,
        color,
      });
    };

    const drawGlowingParticle = (p, alpha) => {
      const glowRadius =
        effectMode === "orbs" ? p.radius : p.radius * 3.4;
      const grad = ctx.createRadialGradient(
        p.x,
        p.y,
        0,
        p.x,
        p.y,
        glowRadius
      );
      grad.addColorStop(0, rgba(p.color, alpha));
      grad.addColorStop(0.45, rgba(p.color, alpha * 0.38));
      grad.addColorStop(1, rgba(p.color, 0));

      ctx.beginPath();
      ctx.arc(p.x, p.y, glowRadius, 0, Math.PI * 2);
      ctx.fillStyle = grad;
      ctx.fill();

      if (effectMode !== "orbs") {
        ctx.beginPath();
        ctx.arc(p.x, p.y, p.radius * 0.72, 0, Math.PI * 2);
        ctx.fillStyle = isLight
          ? rgba(p.color, Math.min(0.92, alpha + 0.25))
          : `rgba(224, 242, 254, ${Math.min(0.95, alpha + 0.15)})`;
        ctx.fill();
      }
    };

    const render = () => {
      ctx.clearRect(0, 0, width, height);

      for (let i = 0; i < particles.length; i += 1) {
        const p = particles[i];
        p.phase += p.twinkleSpeed;

        if (effectMode === "constellation") {
          p.x += p.vx;
          p.y += p.vy;
          if (p.x < 0 || p.x > width) p.vx *= -1;
          if (p.y < 0 || p.y > height) p.vy *= -1;
        } else if (effectMode === "orbs") {
          p.y += p.vy;
          p.x += Math.sin(p.phase) * 0.45;
          if (p.y < -p.radius * 2) {
            p.y = height + p.radius * 2;
            p.x = Math.random() * width;
          }
        } else {
          p.y += p.vy;
          p.x += Math.sin(p.phase) * p.swayAmp + p.vx * 0.3;
          if (p.y > height + 14) {
            p.y = -14;
            p.x = Math.random() * width;
          }
          if (p.x > width + 14) p.x = -14;
          if (p.x < -14) p.x = width + 14;
        }

        const dx = p.x - pointer.x;
        const dy = p.y - pointer.y;
        const dist = Math.hypot(dx, dy);
        if (dist > 0 && dist < 130) {
          const force = (130 - dist) / 130;
          p.x += (dx / dist) * force * 1.4;
          p.y += (dy / dist) * force * 1.4;
        }

        const pulse = 0.55 + 0.45 * Math.sin(p.phase);
        const alpha =
          effectMode === "orbs"
            ? (isLight ? 0.24 : 0.26) * pulse
            : (isLight ? 0.62 : 0.8) * pulse;

        drawGlowingParticle(p, alpha);

        if (effectMode === "constellation") {
          for (let j = i + 1; j < particles.length; j += 1) {
            const p2 = particles[j];
            const d = Math.hypot(p.x - p2.x, p.y - p2.y);
            if (d < 135) {
              const lineAlpha = (1 - d / 135) * (isLight ? 0.26 : 0.34);
              ctx.beginPath();
              ctx.moveTo(p.x, p.y);
              ctx.lineTo(p2.x, p2.y);
              ctx.strokeStyle = rgba(p.color, lineAlpha);
              ctx.lineWidth = 1;
              ctx.stroke();
            }
          }
        }
      }

      if (effectMode === "aurora-snow" || effectMode === "shooting-stars") {
        nextStarTimer -= 1;
        if (nextStarTimer <= 0) {
          spawnShootingStar();
          nextStarTimer =
            effectMode === "shooting-stars"
              ? 45 + Math.random() * 65
              : 135 + Math.random() * 165;
        }

        for (let i = shootingStars.length - 1; i >= 0; i -= 1) {
          const s = shootingStars[i];
          s.x += s.vx;
          s.y += s.vy;
          s.life -= s.decay;

          if (s.life <= 0) {
            shootingStars.splice(i, 1);
            continue;
          }

          const mag = Math.hypot(s.vx, s.vy) || 1;
          const tailX = s.x - (s.vx / mag) * s.length;
          const tailY = s.y - (s.vy / mag) * s.length;

          const grad = ctx.createLinearGradient(s.x, s.y, tailX, tailY);
          grad.addColorStop(
            0,
            isLight
              ? rgba(s.color, 0.85 * s.life)
              : `rgba(224, 242, 254, ${0.95 * s.life})`
          );
          grad.addColorStop(0.35, rgba(s.color, 0.55 * s.life));
          grad.addColorStop(1, rgba(s.color, 0));

          ctx.beginPath();
          ctx.moveTo(s.x, s.y);
          ctx.lineTo(tailX, tailY);
          ctx.strokeStyle = grad;
          ctx.lineWidth = 2.2;
          ctx.lineCap = "round";
          ctx.stroke();
        }
      }

      animId = window.requestAnimationFrame(render);
    };

    render();

    return () => {
      window.removeEventListener("mousemove", handleMouseMove);
      window.removeEventListener("mouseleave", handleMouseLeave);
      window.removeEventListener("resize", handleResize);
      window.cancelAnimationFrame(animId);
    };
  }, [resolvedTheme, effectMode]);

  return (
    <canvas
      ref={canvasRef}
      aria-hidden="true"
      style={{
        position: "fixed",
        inset: 0,
        width: "100vw",
        height: "100vh",
        pointerEvents: "none",
        zIndex: 0,
      }}
    />
  );
}