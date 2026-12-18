/*
 * ============================================================================
 * File: frontend/src/components/SnowBackground.jsx
 * Purpose in our project:
 *   Provides a decorative, full-screen HTML5 Canvas background layer for the
 *   dashboard UI with theme-aware particle animations (falling snow with
 *   shooting stars, floating orbs, or interactive constellation lines).
 * Responsibilities:
 *   - Respects the user's "prefers-reduced-motion" accessibility setting.
 *   - Adapts color palettes and opacity to the active light or dark theme.
 *   - Tracks mouse cursor proximity to gently repel nearby particles.
 *   - Cleans up window event listeners and animation frames on unmount.
 * ============================================================================
 */

// Import React and the useEffect / useRef hooks so we can manage the canvas DOM node and animation lifecycle.
import React, { useEffect, useRef } from "react";

// Color palettes for light and dark themes so particles blend naturally with the current UI background.
const PALETTES = {
  // Earthy greens and warm gold accents used when the app is in light mode.
  light: [
    // RGB tuple for an emerald leaf shade.
    { r: 5, g: 150, b: 105 },    // Emerald Leaf
    // RGB tuple for a fresh mint green shade.
    { r: 16, g: 185, b: 129 },   // Fresh Mint
    // RGB tuple for a bright meadow lime shade.
    { r: 101, g: 163, b: 13 },   // Meadow Lime
    // RGB tuple for a deep forest teal shade.
    { r: 13, g: 148, b: 136 },   // Forest Teal
    // RGB tuple for a warm sunlight amber-gold accent.
    { r: 202, g: 138, b: 4 },    // Warm Sunlight
  ],
  // Cool sky, indigo, and cyan accents used when the app is in dark mode.
  dark: [
    // RGB tuple for electric sky blue.
    { r: 56, g: 189, b: 248 },   // Electric Sky Blue
    // RGB tuple for cosmic blue.
    { r: 96, g: 165, b: 250 },   // Cosmic Blue
    // RGB tuple for indigo glow.
    { r: 129, g: 140, b: 248 },  // Indigo Glow
    // RGB tuple for cyan ice.
    { r: 34, g: 211, b: 238 },   // Cyan Ice
    // RGB tuple for pale starlight blue.
    { r: 186, g: 230, b: 253 },  // Starlight Blue
  ],
};

// Helper function that converts an { r, g, b } palette object and an opacity value into a CSS rgba() color string.
function rgba(c, a) {
  // Return the formatted CSS rgba() string needed by the 2D canvas fillStyle and strokeStyle properties.
  return `rgba(${c.r}, ${c.g}, ${c.b}, ${a})`;
}

// Main SnowBackground component accepting the resolved theme ("light" or "dark") and visual effect mode.
export default function SnowBackground({
  resolvedTheme = "light",
  effectMode = "aurora-snow",
}) {
  // Hold a mutable reference to the underlying <canvas> DOM element so we can draw on it without triggering re-renders.
  const canvasRef = useRef(null);

  // Set up the 2D canvas animation loop and window listeners whenever the theme or effect mode changes.
  useEffect(() => {
    // Honor OS/browser reduced-motion accessibility preferences by skipping the animation completely if enabled.
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return undefined;
    // Read the current <canvas> element from the ref.
    const canvas = canvasRef.current;
    // Guard against the canvas not being mounted yet.
    if (!canvas) return undefined;
    // Obtain the 2D rendering context used to draw gradients, circles, and lines.
    const ctx = canvas.getContext("2d");
    // Exit early if the browser cannot provide a 2D canvas context.
    if (!ctx) return undefined;

    // Store the requestAnimationFrame handle so we can cancel the loop during cleanup.
    let animId;
    // Initialize the canvas drawing buffer width to match the current browser viewport width.
    let width = (canvas.width = window.innerWidth);
    // Initialize the canvas drawing buffer height to match the current browser viewport height.
    let height = (canvas.height = window.innerHeight);

    // Determine whether we are currently rendering for dark mode.
    const isDark = resolvedTheme === "dark";
    // Pick the matching color palette for dark or light mode.
    const palette = isDark ? PALETTES.dark : PALETTES.light;
    // Convenience flag for light-mode-specific alpha and core color adjustments.
    const isLight = !isDark;

    // Track the user's cursor coordinates off-screen by default so particles stay undisturbed until the mouse enters.
    const pointer = { x: -9999, y: -9999 };
    // Update the tracked pointer position whenever the mouse moves over the window.
    const handleMouseMove = (e) => {
      // Save the cursor's horizontal viewport coordinate.
      pointer.x = e.clientX;
      // Save the cursor's vertical viewport coordinate.
      pointer.y = e.clientY;
    };
    // Reset the pointer coordinates off-screen when the cursor leaves the window so particles stop reacting.
    const handleMouseLeave = () => {
      // Move the virtual pointer horizontally off-screen.
      pointer.x = -9999;
      // Move the virtual pointer vertically off-screen.
      pointer.y = -9999;
    };
    // Resize the canvas drawing buffer whenever the browser window changes dimensions to prevent stretching.
    const handleResize = () => {
      // Update both our cached width variable and the canvas pixel width.
      width = canvas.width = window.innerWidth;
      // Update both our cached height variable and the canvas pixel height.
      height = canvas.height = window.innerHeight;
    };

    // Listen passively for mouse movement across the window for gentle particle interaction.
    window.addEventListener("mousemove", handleMouseMove, { passive: true });
    // Listen for the mouse leaving the window to clear the interaction point.
    window.addEventListener("mouseleave", handleMouseLeave);
    // Listen for viewport resize events so the canvas always covers the full screen cleanly.
    window.addEventListener("resize", handleResize);

    // Choose particle count based on the active visual mode and screen area (clamped between 55 and 115 for snow).
    const baseCount =
      effectMode === "orbs"
        ? 26
        : effectMode === "constellation"
        ? 64
        : Math.min(115, Math.max(55, Math.floor((width * height) / 15000)));

    // Pre-generate the array of particles with randomized positions, depths, velocities, and twinkle phases.
    const particles = Array.from({ length: baseCount }, (_, i) => {
      // Cycle evenly through the active color palette so all theme colors appear.
      const color = palette[i % palette.length];
      // Assign a pseudo-depth factor (0.45 to 1.30) to create a subtle parallax sense of distance.
      const depth = 0.45 + Math.random() * 0.85;
      // Return the initial state object for this particle.
      return {
        // Random starting horizontal position across the viewport.
        x: Math.random() * width,
        // Random starting vertical position across the viewport.
        y: Math.random() * height,
        // Persist depth so size and speed remain consistent for this particle.
        depth,
        // Large soft radius for "orbs" mode, or smaller depth-scaled radius for snow/constellation modes.
        radius:
          effectMode === "orbs"
            ? 24 + Math.random() * 48
            : (1.7 + Math.random() * 2.8) * depth,
        // Gentle horizontal drift velocity scaled by depth.
        vx: (Math.random() - 0.5) * 0.65 * depth,
        // Vertical velocity: upward float for orbs, omnidirectional drift for constellations, downward fall for snow.
        vy:
          effectMode === "orbs"
            ? -(0.22 + Math.random() * 0.45)
            : effectMode === "constellation"
            ? (Math.random() - 0.5) * 0.65
            : (0.4 + Math.random() * 1.05) * depth,
        // Random starting phase angle (0 to 2π) so particles do not pulse in lockstep.
        phase: Math.random() * Math.PI * 2,
        // Speed at which this particle's glow pulses over time.
        twinkleSpeed: 0.015 + Math.random() * 0.024,
        // Amplitude of horizontal sinusoidal sway while falling.
        swayAmp: 0.45 + Math.random() * 0.9,
        // Palette color assigned to this particle.
        color,
      };
    });

    // Active shooting star streaks currently animating across the canvas.
    const shootingStars = [];
    // Countdown timer (in animation frames) until the next shooting star spawns.
    let nextStarTimer = 70;

    // Create a new diagonal shooting star near the upper portion of the screen.
    const spawnShootingStar = () => {
      // Pick a random color from the current theme's palette.
      const color = palette[Math.floor(Math.random() * palette.length)];
      // Start within the left 85% of the viewport width so the diagonal streak stays visible.
      const startX = Math.random() * width * 0.85;
      // Start within the top 35% of the viewport height.
      const startY = Math.random() * height * 0.35;
      // Randomize streak speed between 7.5 and 13 pixels per frame.
      const speed = 7.5 + Math.random() * 5.5;
      // Aim roughly at a 45-degree downward-right angle with slight random variation.
      const angle = Math.PI / 4 + (Math.random() - 0.5) * 0.2;
      // Append the new shooting star state object to the active list.
      shootingStars.push({
        // Current X coordinate of the star head.
        x: startX,
        // Current Y coordinate of the star head.
        y: startY,
        // Horizontal velocity component.
        vx: Math.cos(angle) * speed,
        // Vertical velocity component.
        vy: Math.sin(angle) * speed,
        // Visual length of the fading tail in pixels.
        length: 85 + Math.random() * 75,
        // Remaining normalized lifetime (starts at 1.0 and fades to 0).
        life: 1,
        // Amount of lifetime subtracted per frame.
        decay: 0.018 + Math.random() * 0.012,
        // Assigned palette color for the star's trail.
        color,
      });
    };

    // Draw a single particle with a radial outer glow and, for non-orb modes, a brighter inner core.
    const drawGlowingParticle = (p, alpha) => {
      // Use the particle radius directly for large orbs, or expand the glow halo 3.4x for small snow/star dots.
      const glowRadius =
        effectMode === "orbs" ? p.radius : p.radius * 3.4;
      // Build a radial gradient from the particle center outward to create a soft halo.
      const grad = ctx.createRadialGradient(
        p.x,
        p.y,
        0,
        p.x,
        p.y,
        glowRadius
      );
      // Full target opacity at the center of the glow.
      grad.addColorStop(0, rgba(p.color, alpha));
      // Smooth mid-point falloff at 45% of the glow radius.
      grad.addColorStop(0.45, rgba(p.color, alpha * 0.38));
      // Fade cleanly to transparent at the outer edge so particles blend seamlessly.
      grad.addColorStop(1, rgba(p.color, 0));

      // Begin a circular path for the soft glow halo.
      ctx.beginPath();
      // Define a full 360-degree circle around the particle's position.
      ctx.arc(p.x, p.y, glowRadius, 0, Math.PI * 2);
      // Apply the radial gradient as the fill style.
      ctx.fillStyle = grad;
      // Render the glow halo onto the canvas.
      ctx.fill();

      // For snow, constellation, and shooting-star modes, draw a sharper inner core so each point reads crisply.
      if (effectMode !== "orbs") {
        // Begin a smaller circular path for the inner particle core.
        ctx.beginPath();
        // Draw the core at 72% of the particle's base radius.
        ctx.arc(p.x, p.y, p.radius * 0.72, 0, Math.PI * 2);
        // Use a stronger palette tint in light mode or a bright icy highlight in dark mode.
        ctx.fillStyle = isLight
          ? rgba(p.color, Math.min(0.92, alpha + 0.25))
          : `rgba(224, 242, 254, ${Math.min(0.95, alpha + 0.15)})`;
        // Fill the crisp inner core.
        ctx.fill();
      }
    };

    // Main animation frame callback: updates physics, draws particles/lines/stars, and schedules the next frame.
    const render = () => {
      // Wipe the entire canvas before drawing the next frame.
      ctx.clearRect(0, 0, width, height);

      // Update and render each background particle.
      for (let i = 0; i < particles.length; i += 1) {
        // Grab the current particle object.
        const p = particles[i];
        // Advance the oscillation phase for twinkling and sinusoidal sway.
        p.phase += p.twinkleSpeed;

        // Update position according to the selected background effect mode.
        if (effectMode === "constellation") {
          // Move horizontally at constant velocity.
          p.x += p.vx;
          // Move vertically at constant velocity.
          p.y += p.vy;
          // Bounce off the left or right edge of the viewport.
          if (p.x < 0 || p.x > width) p.vx *= -1;
          // Bounce off the top or bottom edge of the viewport.
          if (p.y < 0 || p.y > height) p.vy *= -1;
        } else if (effectMode === "orbs") {
          // Float steadily upward.
          p.y += p.vy;
          // Add gentle horizontal wave motion.
          p.x += Math.sin(p.phase) * 0.45;
          // Wrap an orb back to just below the bottom edge once it drifts completely off the top.
          if (p.y < -p.radius * 2) {
            // Position just below the visible viewport.
            p.y = height + p.radius * 2;
            // Re-randomize horizontal placement for variety.
            p.x = Math.random() * width;
          }
        } else {
          // Fall downward in snow / shooting-star modes.
          p.y += p.vy;
          // Combine sinusoidal sway with subtle horizontal drift.
          p.x += Math.sin(p.phase) * p.swayAmp + p.vx * 0.3;
          // Wrap particles that fall below the bottom back to just above the top edge.
          if (p.y > height + 14) {
            // Reset slightly off-screen above the top.
            p.y = -14;
            // Pick a new random horizontal entry position.
            p.x = Math.random() * width;
          }
          // Wrap particles horizontally if they drift past the right edge.
          if (p.x > width + 14) p.x = -14;
          // Wrap particles horizontally if they drift past the left edge.
          if (p.x < -14) p.x = width + 14;
        }

        // Compute horizontal distance from the mouse cursor to this particle.
        const dx = p.x - pointer.x;
        // Compute vertical distance from the mouse cursor to this particle.
        const dy = p.y - pointer.y;
        // Compute Euclidean distance between the cursor and the particle.
        const dist = Math.hypot(dx, dy);
        // Gently push particles away when the cursor comes within a 130px radius.
        if (dist > 0 && dist < 130) {
          // Normalize repulsion strength from 0 (at 130px) to 1 (at 0px).
          const force = (130 - dist) / 130;
          // Nudge the particle horizontally away from the cursor.
          p.x += (dx / dist) * force * 1.4;
          // Nudge the particle vertically away from the cursor.
          p.y += (dy / dist) * force * 1.4;
        }

        // Calculate a smooth pulsing multiplier between 0.10 and 1.00 using a sine wave.
        const pulse = 0.55 + 0.45 * Math.sin(p.phase);
        // Scale opacity by mode and theme so orbs stay subtle while smaller flakes remain visible.
        const alpha =
          effectMode === "orbs"
            ? (isLight ? 0.24 : 0.26) * pulse
            : (isLight ? 0.62 : 0.8) * pulse;

        // Render the particle's glow and core at its updated position.
        drawGlowingParticle(p, alpha);

        // In constellation mode, draw faint connecting lines between nearby pairs of particles.
        if (effectMode === "constellation") {
          // Check only higher-indexed particles (j > i) so each pair is drawn once instead of twice.
          for (let j = i + 1; j < particles.length; j += 1) {
            // Reference the second particle in the pair.
            const p2 = particles[j];
            // Measure the distance between the two particles.
            const d = Math.hypot(p.x - p2.x, p.y - p2.y);
            // Connect the pair only when they are within 135px of each other.
            if (d < 135) {
              // Fade the line opacity linearly as the distance approaches 135px.
              const lineAlpha = (1 - d / 135) * (isLight ? 0.26 : 0.34);
              // Start a line path between the two particles.
              ctx.beginPath();
              // Move the pen to the first particle's coordinates.
              ctx.moveTo(p.x, p.y);
              // Draw a straight segment to the second particle's coordinates.
              ctx.lineTo(p2.x, p2.y);
              // Color the line using the first particle's palette color and computed alpha.
              ctx.strokeStyle = rgba(p.color, lineAlpha);
              // Keep constellation lines thin and delicate at 1px.
              ctx.lineWidth = 1;
              // Render the connecting line onto the canvas.
              ctx.stroke();
            }
          }
        }
      }

      // Spawn and animate occasional shooting stars in aurora-snow and shooting-stars modes.
      if (effectMode === "aurora-snow" || effectMode === "shooting-stars") {
        // Count down one frame toward the next shooting star spawn.
        nextStarTimer -= 1;
        // When the timer hits zero, launch a new shooting star and schedule the next one.
        if (nextStarTimer <= 0) {
          // Spawn a new diagonal shooting star.
          spawnShootingStar();
          // Reset the cooldown shorter in dedicated shooting-stars mode, or longer in aurora-snow mode.
          nextStarTimer =
            effectMode === "shooting-stars"
              ? 45 + Math.random() * 65
              : 135 + Math.random() * 165;
        }

        // Iterate backward through active shooting stars so expired ones can be safely spliced out.
        for (let i = shootingStars.length - 1; i >= 0; i -= 1) {
          // Grab the current shooting star object.
          const s = shootingStars[i];
          // Advance the star head horizontally.
          s.x += s.vx;
          // Advance the star head vertically.
          s.y += s.vy;
          // Decrease remaining lifetime each frame.
          s.life -= s.decay;

          // Remove the shooting star once it has completely faded out.
          if (s.life <= 0) {
            // Splice the expired star out of the array.
            shootingStars.splice(i, 1);
            // Skip drawing this expired star.
            continue;
          }

          // Compute the speed magnitude (fallback to 1 to avoid division by zero) to normalize the direction vector.
          const mag = Math.hypot(s.vx, s.vy) || 1;
          // Compute the tail's X coordinate by stepping backward along the velocity direction.
          const tailX = s.x - (s.vx / mag) * s.length;
          // Compute the tail's Y coordinate by stepping backward along the velocity direction.
          const tailY = s.y - (s.vy / mag) * s.length;

          // Create a linear gradient from the bright head to the transparent tail end.
          const grad = ctx.createLinearGradient(s.x, s.y, tailX, tailY);
          // Brightest color stop at the leading head of the shooting star.
          grad.addColorStop(
            0,
            isLight
              ? rgba(s.color, 0.85 * s.life)
              : `rgba(224, 242, 254, ${0.95 * s.life})`
          );
          // Mid-tail tint using the star's assigned palette color.
          grad.addColorStop(0.35, rgba(s.color, 0.55 * s.life));
          // Fully transparent stop at the end of the tail.
          grad.addColorStop(1, rgba(s.color, 0));

          // Start a line path for the shooting star streak.
          ctx.beginPath();
          // Start drawing at the leading head.
          ctx.moveTo(s.x, s.y);
          // Extend the streak back to the calculated tail position.
          ctx.lineTo(tailX, tailY);
          // Apply the fading head-to-tail gradient.
          ctx.strokeStyle = grad;
          // Use a slightly thicker 2.2px stroke so the streak stands out clearly.
          ctx.lineWidth = 2.2;
          // Round the line ends for a smooth comet-like tip.
          ctx.lineCap = "round";
          // Render the shooting star onto the canvas.
          ctx.stroke();
        }
      }

      // Queue the next frame synchronized with the display refresh rate.
      animId = window.requestAnimationFrame(render);
    };

    // Start the animation loop immediately on mount.
    render();

    // Cleanup function executed on unmount or when dependencies change to prevent memory/CPU leaks.
    return () => {
      // Detach the mousemove listener.
      window.removeEventListener("mousemove", handleMouseMove);
      // Detach the mouseleave listener.
      window.removeEventListener("mouseleave", handleMouseLeave);
      // Detach the resize listener.
      window.removeEventListener("resize", handleResize);
      // Cancel the scheduled animation frame so the loop stops cleanly.
      window.cancelAnimationFrame(animId);
    };
  }, [resolvedTheme, effectMode]);

  // Render a fixed, non-interactive full-viewport canvas behind all UI panels.
  return (
    <canvas
      // Attach the React ref so useEffect can access the DOM canvas and its 2D context.
      ref={canvasRef}
      // Hide this purely decorative canvas from screen readers.
      aria-hidden="true"
      // Position fixed across the entire viewport without intercepting clicks or scrolling.
      style={{
        // Pin to the viewport so scrolling content moves over the background.
        position: "fixed",
        // Stretch to all four edges (top, right, bottom, left = 0).
        inset: 0,
        // Match full viewport width.
        width: "100vw",
        // Match full viewport height.
        height: "100vh",
        // Let all mouse clicks and hover events pass through to the foreground UI.
        pointerEvents: "none",
        // Keep the background canvas behind the application's main content layers.
        zIndex: 0,
      }}
    />
  );
}