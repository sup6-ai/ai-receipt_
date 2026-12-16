/*
 * File: frontend/src/components/Receipt.jsx
 * Purpose in project:
 *   This file implements the itemized "AI Receipt" presentation and export module
 *   for individual AI inference telemetry records in our React frontend.
 * Responsibilities:
 *   1. Normalize and safely extract display-ready receipt fields (ID, model,
 *      token count, energy in kWh, carbon footprint in g/kg CO₂, cost, currency,
 *      FX rate, formatted timestamp, and estimation basis) via `extractReceiptFields`.
 *   2. Render an HTML5 Canvas graphic of the receipt and trigger a high-DPI PNG
 *      file download via `downloadCompactReceiptPng` (supporting light and dark themes).
 *   3. Render the interactive on-screen `Receipt` React component with a branded
 *      banner, download button, metric KPI cards, and estimation methodology note.
 */

// Import currency and numeric formatting helpers so monetary values and quantities
// (tokens, kWh, grams/kilograms of CO₂) render consistently across the application.
import {formatMoney, formatQuantity} from '../currency';
// Import React so JSX syntax in the Receipt component compiles and renders properly.
import React from "react";

// Helper function that converts an unknown telemetry value into a safe display string.
// Why we need it: API payloads may contain null, undefined, objects, or numbers, and
// rendering raw objects or null values directly in UI/Canvas text would break output.
function safeText(val, fallback = "") {
  // Return the fallback immediately when the input is null or undefined so nothing prints "null".
  if (val === null || val === undefined) return fallback;
  // Allow primitive text, numbers, and booleans to be coerced cleanly into strings.
  if (
    typeof val === "string" ||
    typeof val === "number" ||
    typeof val === "boolean"
  ) {
    // Convert the validated primitive value to a string and return it.
    return String(val);
  }
  // Fall back to the default string for any non-primitive type (e.g., objects or arrays).
  return fallback;
}

// Extracts and computes all formatted fields needed by both the PNG canvas exporter
// and the on-screen Receipt component so both views always stay in sync.
export function extractReceiptFields(receipt, orgName = "Organisation") {
  // Safely extract the receipt identifier, defaulting to "Unknown" if absent.
  const id = safeText(receipt?.id, "Unknown");
  // Define a local guard helper that accepts only finite numbers (rejecting NaN, Infinity, or strings).
  const num = v => typeof v === 'number' && Number.isFinite(v) ? v : null;
  // Parse input (prompt) and output (completion) token counts safely as numbers or null.
  const input = num(receipt?.input_tokens), output = num(receipt?.output_tokens);
  // Parse estimated carbon emissions in grams of CO₂.
  const carbonG = num(receipt?.co2_g);
  // Parse the ISO timestamp into a Date object if present; otherwise store null.
  const date = receipt?.at ? new Date(receipt.at) : null;
  // Return a single normalized view-model object consumed by both UI and PNG rendering.
  return {id, shortId:id.slice(0,18), orgName:safeText(orgName,"Organisation"),
    model:safeText(receipt?.model,"Unknown"), tokens:input===null||output===null?null:input+output,
    energyKwh:num(receipt?.energy_kwh), carbonG, carbonKg:carbonG===null?null:carbonG/1000,
    cost:num(receipt?.estimated_cost), currency:receipt?.currency, fxRate:receipt?.fx_rate, fxDate:receipt?.fx_date,
    formattedDate:date && !Number.isNaN(date.getTime()) ? date.toLocaleString() : 'Unknown',
    basis:receipt?.details?.environment_basis || (carbonG===null?'Unavailable':'Historical estimate')};
}
// Create a concise alias `fmt` for `formatQuantity` to keep metric formatting calls readable.
const fmt = formatQuantity;


// Utility function that traces a rectangle path with rounded corners on a 2D canvas context.
// Why we need it: HTML5 Canvas `fillRect` only draws sharp corners, whereas our receipt card,
// emblem badge, status pill, and metric boxes all use modern rounded-corner geometry.
function drawRoundedRect(ctx, x, y, w, h, r) {
  // Clamp the corner radius to at most half the width or height so arcs never overlap.
  const radius = Math.min(r, w / 2, h / 2);
  // Start a fresh sub-path for the rounded rectangle outline.
  ctx.beginPath();
  // Move the pen to the top edge just after the top-left rounded corner.
  ctx.moveTo(x + radius, y);
  // Draw the top edge and arc smoothly into the top-right corner.
  ctx.arcTo(x + w, y, x + w, y + h, radius);
  // Draw the right edge and arc smoothly into the bottom-right corner.
  ctx.arcTo(x + w, y + h, x, y + h, radius);
  // Draw the bottom edge and arc smoothly into the bottom-left corner.
  ctx.arcTo(x, y + h, x, y, radius);
  // Draw the left edge and arc smoothly back into the top-left corner.
  ctx.arcTo(x, y, x + w, y, radius);
  // Close the path so subsequent fill() or stroke() calls render a sealed shape.
  ctx.closePath();
}

// Generates a crisp, shareable PNG image of a single AI telemetry receipt using HTML5 Canvas
// and immediately triggers a browser download. Why we need it: Users need a portable visual
// artifact for reporting or sharing without relying on browser print-to-PDF dialogs.
export function downloadCompactReceiptPng({
  receipt,
  orgName = "Organisation",
  appName = "AI Receipt",
  resolvedTheme = "light",
}) {
  // Abort early if no receipt object was provided to avoid rendering an empty card.
  if (!receipt) return;
  // Normalize all receipt values and fallback strings using the shared extractor.
  const data = extractReceiptFields(receipt, orgName);
  // Determine whether dark-mode or light-mode color palettes should be drawn.
  const isDark = resolvedTheme === "dark";

  // Define the logical CSS-pixel dimensions of the exported receipt poster.
  const width = 680;
  // Set the logical height of the receipt image to fit banner, 2x2 grid, cost box, and footer.
  const height = 740;
  // Use a 2x device scale factor (retina resolution) so text and borders look sharp when zoomed.
  const scale = 2;

  // Create an off-screen HTML5 <canvas> element solely for image synthesis.
  const canvas = document.createElement("canvas");
  // Set the physical pixel width (logical width * 2x scale) on the backing buffer.
  canvas.width = width * scale;
  // Set the physical pixel height (logical height * 2x scale) on the backing buffer.
  canvas.height = height * scale;
  // Acquire the 2D drawing API context from the off-screen canvas.
  const ctx = canvas.getContext("2d");
  // Guard against environments where 2D canvas context creation fails or is unsupported.
  if (!ctx) return;

  // Scale the drawing coordinate system by 2x so all subsequent coordinates use logical pixels.
  ctx.scale(scale, scale);

  // Outer vibrant background frame
  // Create a diagonal linear gradient covering the entire canvas background.
  const outerBg = ctx.createLinearGradient(0, 0, width, height);
  // Choose deep navy tones for dark mode or soft mint-emerald tones for light mode.
  if (isDark) {
    // Start dark-mode background gradient with deep midnight blue.
    outerBg.addColorStop(0, "#040d21");
    // Transition through rich slate navy at the midpoint.
    outerBg.addColorStop(0.5, "#0a1d42");
    // End with dark indigo-navy in the bottom-right corner.
    outerBg.addColorStop(1, "#091836");
  } else {
    // Start light-mode background gradient with soft mint green.
    outerBg.addColorStop(0, "#d1fae5");
    // Transition through pale emerald tint at the midpoint.
    outerBg.addColorStop(0.5, "#ecfdf5");
    // End with soft lime-mint tint in the bottom-right corner.
    outerBg.addColorStop(1, "#dcfce7");
  }
  // Assign the gradient as the active fill style.
  ctx.fillStyle = outerBg;
  // Paint the outer background across the full canvas area.
  ctx.fillRect(0, 0, width, height);

  // Subtle decorative glow circles
  // Build a radial gradient in the top-left corner to create an ambient highlight glow.
  const glow1 = ctx.createRadialGradient(110, 90, 10, 110, 90, 220);
  // Set the inner glow color depending on the active theme (sky blue vs. emerald).
  glow1.addColorStop(
    0,
    isDark ? "rgba(56, 189, 248, 0.25)" : "rgba(16, 185, 129, 0.24)"
  );
  // Fade the radial glow smoothly to transparent at its outer edge.
  glow1.addColorStop(1, "rgba(0,0,0,0)");
  // Apply the top-left radial glow across the canvas.
  ctx.fillStyle = glow1;
  // Paint the glow layer over the background gradient.
  ctx.fillRect(0, 0, width, height);

  // Build a second radial gradient in the bottom-right corner for balanced visual depth.
  const glow2 = ctx.createRadialGradient(580, 650, 10, 580, 650, 240);
  // Set the inner glow color (indigo in dark mode, lime green in light mode).
  glow2.addColorStop(
    0,
    isDark ? "rgba(129, 140, 248, 0.24)" : "rgba(132, 204, 22, 0.24)"
  );
  // Fade the second radial glow smoothly to full transparency.
  glow2.addColorStop(1, "rgba(0,0,0,0)");
  // Apply the bottom-right radial glow as the fill style.
  ctx.fillStyle = glow2;
  // Paint the second glow layer onto the canvas.
  ctx.fillRect(0, 0, width, height);

  // Main Receipt Card
  // Compute the left inset of the inner receipt card (36px margin on left).
  const cardX = 36;
  // Compute the top inset of the inner receipt card (32px margin on top).
  const cardY = 32;
  // Compute the inner card width leaving symmetric 36px margins on both sides.
  const cardW = width - 72;
  // Compute the inner card height leaving symmetric 32px margins top and bottom.
  const cardH = height - 64;

  // Save canvas state before setting drop-shadow properties so shadows do not leak to later shapes.
  ctx.save();
  // Configure a soft shadow color appropriate for dark or light background contrast.
  ctx.shadowColor = isDark
    ? "rgba(2, 6, 23, 0.65)"
    : "rgba(6, 78, 59, 0.16)";
  // Set shadow blur radius to elevate the card visually off the frame.
  ctx.shadowBlur = 28;
  // Offset the shadow downward so lighting appears to come from above.
  ctx.shadowOffsetY = 12;
  // Trace the rounded outer boundary of the receipt card.
  drawRoundedRect(ctx, cardX, cardY, cardW, cardH, 24);
  // Fill the card body with dark slate or crisp white depending on theme.
  ctx.fillStyle = isDark ? "#0b1834" : "#ffffff";
  // Render the card background along with its drop shadow.
  ctx.fill();
  // Restore canvas state to clear shadow settings for crisp subsequent strokes and text.
  ctx.restore();

  // Trace the card perimeter again to draw a clean border stroke around it.
  drawRoundedRect(ctx, cardX, cardY, cardW, cardH, 24);
  // Pick a translucent cyan or emerald border color to frame the card.
  ctx.strokeStyle = isDark
    ? "rgba(56, 189, 248, 0.35)"
    : "rgba(5, 150, 105, 0.28)";
  // Set the card outline stroke thickness to 2 logical pixels.
  ctx.lineWidth = 2;
  // Draw the card border stroke.
  ctx.stroke();

  // Top Gradient Banner inside Card
  // Define the height of the branded header banner at the top of the receipt card.
  const bannerH = 168;
  // Save canvas state before clipping so the header banner inherits the card's rounded top corners.
  ctx.save();
  // Trace the card's rounded rectangle as a clipping mask.
  drawRoundedRect(ctx, cardX, cardY, cardW, cardH, 24);
  // Restrict subsequent drawing to stay inside the rounded card boundary.
  ctx.clip();

  // Create a vibrant diagonal gradient spanning the header banner area.
  const headerGrad = ctx.createLinearGradient(
    cardX,
    cardY,
    cardX + cardW,
    cardY + bannerH
  );
  // Populate banner gradient stops for dark mode (sky-to-indigo) or light mode (emerald-to-lime).
  if (isDark) {
    // Start dark header gradient with bright sky blue.
    headerGrad.addColorStop(0, "#0284c7");
    // Transition through royal blue past the midpoint.
    headerGrad.addColorStop(0.55, "#2563eb");
    // End with rich indigo on the right side.
    headerGrad.addColorStop(1, "#4f46e5");
  } else {
    // Start light header gradient with deep emerald green.
    headerGrad.addColorStop(0, "#059669");
    // Transition through vibrant emerald past the midpoint.
    headerGrad.addColorStop(0.55, "#10b981");
    // End with warm lime green on the right side.
    headerGrad.addColorStop(1, "#65a30d");
  }
  // Apply the banner gradient as the active fill.
  ctx.fillStyle = headerGrad;
  // Paint the top banner rectangle (automatically clipped to rounded top corners).
  ctx.fillRect(cardX, cardY, cardW, bannerH);

  // Subtle diagonal sheen on banner
  // Set a low-opacity white fill to draw a decorative glossy highlight across the banner.
  ctx.fillStyle = "rgba(255, 255, 255, 0.08)";
  // Begin tracing a slanted trapezoidal polygon for the diagonal sheen.
  ctx.beginPath();
  // Start near the top-center-right of the banner.
  ctx.moveTo(cardX + cardW * 0.55, cardY);
  // Extend to the top-right corner of the banner.
  ctx.lineTo(cardX + cardW, cardY);
  // Drop down to the bottom-right corner of the banner.
  ctx.lineTo(cardX + cardW, cardY + bannerH);
  // Angle back to the bottom edge to form the diagonal cut.
  ctx.lineTo(cardX + cardW * 0.35, cardY + bannerH);
  // Close the trapezoidal polygon path.
  ctx.closePath();
  // Fill the diagonal sheen overlay.
  ctx.fill();
  // Restore canvas state to remove the rounded-card clipping mask.
  ctx.restore();

  // Brand Emblem Box
  // Compute the standard horizontal inner padding inside the card (32px from card left).
  const padX = cardX + 32;
  // Draw the rounded square container for the "R" brand monogram emblem.
  drawRoundedRect(ctx, padX, cardY + 26, 44, 44, 12);
  // Fill the emblem box with frosted semi-transparent white.
  ctx.fillStyle = "rgba(255, 255, 255, 0.22)";
  // Paint the emblem box background.
  ctx.fill();
  // Set solid white ink for the monogram letter.
  ctx.fillStyle = "#ffffff";
  // Select bold 22px sans-serif typography for the "R" monogram.
  ctx.font = "800 22px Inter, Segoe UI, sans-serif";
  // Draw the centered "R" initial inside the emblem box.
  ctx.fillText("R", padX + 14, cardY + 56);

  // Eyebrow & App Name
  // Use slightly translucent white text for the uppercase telemetry eyebrow label.
  ctx.fillStyle = "rgba(255, 255, 255, 0.9)";
  // Set small bold 12px typography for the eyebrow line.
  ctx.font = "700 12px Inter, Segoe UI, sans-serif";
  // Render the app name alongside the "VERIFIED TELEMETRY" tag to the right of the emblem.
  ctx.fillText(
    `${appName.toUpperCase()}  •  VERIFIED TELEMETRY`,
    padX + 58,
    cardY + 43
  );

  // Organisation Title
  // Switch to pure white ink for the main organisation title.
  ctx.fillStyle = "#ffffff";
  // Use extra-bold 28px typography so the organisation name stands out clearly.
  ctx.font = "800 28px Inter, Segoe UI, sans-serif";
  // Draw the safe organisation name directly below the eyebrow label.
  ctx.fillText(data.orgName, padX + 58, cardY + 74);

  // Receipt Hash & Timestamp Pill Row
  // Set crisp near-white text for the monospace receipt identifier line.
  ctx.fillStyle = "rgba(255, 255, 255, 0.92)";
  // Use 13px monospace font so receipt hash characters align cleanly.
  ctx.font = "600 13px Consolas, monospace";
  // Draw the truncated receipt hash/ID prefixed with "RECEIPT #".
  ctx.fillText(`RECEIPT #${data.shortId}`, padX, cardY + 120);

  // Set softer white text for the human-readable timestamp beneath the ID.
  ctx.fillStyle = "rgba(255, 255, 255, 0.85)";
  // Use medium-weight 13px sans-serif typography for the formatted date/time.
  ctx.font = "500 13px Inter, Segoe UI, sans-serif";
  // Draw the formatted local timestamp string.
  ctx.fillText(data.formattedDate, padX, cardY + 142);

  // Status Pill on right of banner
  // Define the width of the "CAPTURED" badge pill.
  const pillW = 128;
  // Define the height of the status badge pill.
  const pillH = 30;
  // Position the pill flush with the right inner padding of the card.
  const pillX = cardX + cardW - 32 - pillW;
  // Position the pill near the top of the banner.
  const pillY = cardY + 30;
  // Trace a full-pill rounded rectangle (radius = half height).
  drawRoundedRect(ctx, pillX, pillY, pillW, pillH, 15);
  // Fill the status pill with semi-transparent white over the gradient banner.
  ctx.fillStyle = "rgba(255, 255, 255, 0.22)";
  // Paint the status pill background.
  ctx.fill();
  // Set solid white text for the status label.
  ctx.fillStyle = "#ffffff";
  // Choose bold 12px sans-serif typography for the status indicator.
  ctx.font = "700 12px Inter, Segoe UI, sans-serif";
  // Render the status dot and "CAPTURED" label centered inside the pill.
  ctx.fillText("● CAPTURED", pillX + 22, pillY + 19);

  // 2x2 Color-Coded Metric Cards
  // Compute the top Y coordinate for the 2x2 telemetry grid below the header banner.
  const gridTop = cardY + bannerH + 28;
  // Define the horizontal and vertical spacing gap between metric cards.
  const gap = 16;
  // Calculate each metric card's width to fit two equal columns inside the inner padding.
  const boxW = (cardW - 64 - gap) / 2;
  // Set a fixed height for each metric card in the 2x2 grid.
  const boxH = 122;

  // Define the four color-coded telemetry cards (Model, Tokens, Electricity, Carbon Footprint)
  // along with their theme-aware accent, background, and border colors.
  const metrics = [
    {
      label: "AI MODEL",
      value: data.model,
      sub: "Connected inference engine",
      accent: isDark ? "#38bdf8" : "#059669",
      bg: isDark ? "rgba(56, 189, 248, 0.10)" : "#ecfdf5",
      border: isDark ? "rgba(56, 189, 248, 0.32)" : "#a7f3d0",
    },
    {
      label: "REPORTED TOKENS",
      value: fmt(data.tokens),
      sub: "Prompt + completion tokens",
      accent: isDark ? "#818cf8" : "#0d9488",
      bg: isDark ? "rgba(129, 140, 248, 0.10)" : "#f0fdfa",
      border: isDark ? "rgba(129, 140, 248, 0.32)" : "#99f6e4",
    },
    {
      label: "ELECTRICITY",
      value: fmt(data.energyKwh,'kWh'),
      sub: data.energyKwh==null?'Estimate unavailable':fmt(data.energyKwh*1000,'Wh estimated'),
      accent: isDark ? "#fbbf24" : "#ca8a04",
      bg: isDark ? "rgba(251, 191, 36, 0.10)" : "#fefce8",
      border: isDark ? "rgba(251, 191, 36, 0.32)" : "#fef08a",
    },
    {
      label: "CARBON FOOTPRINT",
      value: fmt(data.carbonG,'g'),
      sub: fmt(data.carbonKg,'kg CO₂'),
      accent: isDark ? "#34d399" : "#65a30d",
      bg: isDark ? "rgba(52, 211, 153, 0.10)" : "#f7fee7",
      border: isDark ? "rgba(52, 211, 153, 0.32)" : "#d9f99d",
    },
  ];

  // Iterate over each metric definition and paint its card in row-major 2x2 order.
  metrics.forEach((m, index) => {
    // Compute column index (0 for left column, 1 for right column).
    const col = index % 2;
    // Compute row index (0 for top row, 1 for bottom row).
    const row = Math.floor(index / 2);
    // Compute the X coordinate of the current metric card.
    const bx = padX + col * (boxW + gap);
    // Compute the Y coordinate of the current metric card.
    const by = gridTop + row * (boxH + gap);

    // Trace the rounded box outline for the current metric card.
    drawRoundedRect(ctx, bx, by, boxW, boxH, 16);
    // Apply the card's soft theme-aware background fill.
    ctx.fillStyle = m.bg;
    // Paint the metric card background.
    ctx.fill();
    // Set the card's subtle border stroke color.
    ctx.strokeStyle = m.border;
    // Set a crisp 1.5px stroke width for the card border.
    ctx.lineWidth = 1.5;
    // Draw the border around the metric card.
    ctx.stroke();

    // Top color accent strip
    // Trace a small rounded pill bar at the top-left of the card for visual categorization.
    drawRoundedRect(ctx, bx + 16, by + 14, 34, 4, 2);
    // Fill the accent bar with the metric's primary accent color.
    ctx.fillStyle = m.accent;
    // Paint the accent strip.
    ctx.fill();

    // Use muted slate ink for the uppercase metric title label.
    ctx.fillStyle = isDark ? "#94a3b8" : "#475569";
    // Choose bold 11px sans-serif font for the metric heading.
    ctx.font = "700 11px Inter, Segoe UI, sans-serif";
    // Draw the metric label inside the card.
    ctx.fillText(m.label, bx + 16, by + 36);

    // Switch to high-contrast ink for the main metric value.
    ctx.fillStyle = isDark ? "#f8fafc" : "#063729";
    // Choose extra-bold 22px monospace font for clear numerical alignment.
    ctx.font = "800 22px Consolas, monospace";
    // Truncate overly long strings (such as long model names) with an ellipsis so they never overflow.
    const displayVal =
      m.value.length > 18 ? `${m.value.slice(0, 17)}…` : m.value;
    // Render the primary metric value, constraining maximum width to keep card padding intact.
    ctx.fillText(displayVal, bx + 16, by + 72, boxW - 32);

    // Use tinted secondary ink for the explanatory subtitle beneath the value.
    ctx.fillStyle = isDark ? "#7dd3fc" : "#4b7566";
    // Choose medium 12px sans-serif font for the subtitle.
    ctx.font = "500 12px Inter, Segoe UI, sans-serif";
    // Draw the metric subtitle at the bottom of the card.
    ctx.fillText(m.sub, bx + 16, by + 98);
  });

  // Perforated Receipt Divider Line
  // Compute the Y coordinate for the dashed ticket tear-line below the 2x2 grid.
  const divY = gridTop + boxH * 2 + gap + 26;
  // Save canvas state before setting line dash pattern so later strokes remain solid.
  ctx.save();
  // Configure a 7px-dash / 7px-gap pattern to mimic a perforated paper receipt.
  ctx.setLineDash([7, 7]);
  // Begin the horizontal divider path across the card width.
  ctx.beginPath();
  // Start the dashed line 20px inside the left card edge.
  ctx.moveTo(cardX + 20, divY);
  // End the dashed line 20px inside the right card edge.
  ctx.lineTo(cardX + cardW - 20, divY);
  // Set a subtle translucent stroke color matching the active theme.
  ctx.strokeStyle = isDark
    ? "rgba(148, 163, 184, 0.35)"
    : "rgba(5, 150, 105, 0.28)";
  // Set a 1.5px stroke width for the perforated line.
  ctx.lineWidth = 1.5;
  // Draw the perforated divider line.
  ctx.stroke();
  // Restore canvas state to reset the line dash back to solid.
  ctx.restore();

  // Side Ticket Notches
  // Fill semicircular cutouts on the card edges with the outer background color for a ticket look.
  ctx.fillStyle = isDark ? "#081736" : "#dcfce7";
  // Begin the left semicircular notch path centered on the card's left edge.
  ctx.beginPath();
  // Draw a 12px-radius circle at (cardX, divY) to carve out the left notch.
  ctx.arc(cardX, divY, 12, 0, Math.PI * 2);
  // Fill the left notch cutout.
  ctx.fill();
  // Begin the right semicircular notch path centered on the card's right edge.
  ctx.beginPath();
  // Draw a 12px-radius circle at (cardX + cardW, divY) to carve out the right notch.
  ctx.arc(cardX + cardW, divY, 12, 0, Math.PI * 2);
  // Fill the right notch cutout.
  ctx.fill();

  // Highlighted Cost Summary Banner
  // Position the cost summary box 22px below the perforated divider line.
  const totalBoxY = divY + 22;
  // Set the height of the highlighted cost summary box.
  const totalBoxH = 92;
  // Trace the rounded rectangle for the total estimated cost banner.
  drawRoundedRect(ctx, padX, totalBoxY, cardW - 64, totalBoxH, 18);
  // Create a horizontal-diagonal gradient spanning the cost summary box.
  const costGrad = ctx.createLinearGradient(
    padX,
    totalBoxY,
    padX + cardW - 64,
    totalBoxY + totalBoxH
  );
  // Apply dark-mode blue/indigo tint or light-mode emerald/lime tint to the cost banner.
  if (isDark) {
    // Start dark cost gradient with translucent sky blue.
    costGrad.addColorStop(0, "rgba(2, 132, 199, 0.24)");
    // End dark cost gradient with translucent indigo.
    costGrad.addColorStop(1, "rgba(99, 102, 241, 0.24)");
  } else {
    // Start light cost gradient with pale emerald.
    costGrad.addColorStop(0, "#ecfdf5");
    // End light cost gradient with pale lime.
    costGrad.addColorStop(1, "#f7fee7");
  }
  // Set the cost summary gradient as the active fill.
  ctx.fillStyle = costGrad;
  // Paint the cost summary box background.
  ctx.fill();
  // Set a crisp border stroke color around the cost summary box.
  ctx.strokeStyle = isDark
    ? "rgba(56, 189, 248, 0.42)"
    : "rgba(5, 150, 105, 0.35)";
  // Use a 1.5px stroke width for the cost summary border.
  ctx.lineWidth = 1.5;
  // Draw the cost summary box border.
  ctx.stroke();

  // Set heading ink for the "ESTIMATED INFERENCE COST" title on the left of the cost banner.
  ctx.fillStyle = isDark ? "#bae6fd" : "#2d5a4b";
  // Select bold 12px sans-serif font for the cost banner title.
  ctx.font = "700 12px Inter, Segoe UI, sans-serif";
  // Draw the cost summary title inside the left padding of the box.
  ctx.fillText("ESTIMATED INFERENCE COST", padX + 22, totalBoxY + 36);

  // Set softer ink for the disclaimer subtitle directly below the cost title.
  ctx.fillStyle = isDark ? "#7dd3fc" : "#558272";
  // Select medium 12px sans-serif font for the disclaimer text.
  ctx.font = "500 12px Inter, Segoe UI, sans-serif";
  // Draw the disclaimer clarifying that this telemetry receipt is an estimate, not a billing invoice.
  ctx.fillText(
    "Usage estimate, not an invoice",
    padX + 22,
    totalBoxY + 60
  );

  // Use bright highlight ink for the prominent monetary cost figure on the right.
  ctx.fillStyle = isDark ? "#38bdf8" : "#059669";
  // Choose large 32px bold monospace font so the formatted cost stands out cleanly.
  ctx.font = "800 32px Consolas, monospace";
  // Format the estimated cost using the receipt's currency code (e.g., INR or USD).
  const costStr = formatMoney(data.cost,data.currency);
  // Measure the rendered width of the formatted cost string (available for layout checks).
  const costWidth = ctx.measureText(costStr).width;
  // Right-align text drawing so the cost aligns cleanly to the right edge of the box.
  ctx.textAlign = "right";
  // Draw the formatted monetary cost on the right side, capped at 180px max width.
  ctx.fillText(costStr, padX + cardW - 64 - 22, totalBoxY + 56, 180);
  // Reset text alignment back to default left-alignment for the footer text below.
  ctx.textAlign = "left";

  // Bottom Authenticity Footer
  // Set muted ink for the bottom provenance and exchange-rate footer line.
  ctx.fillStyle = isDark ? "#64748b" : "#648b7c";
  // Select compact 11px semi-bold sans-serif font for the footer metadata.
  ctx.font = "600 11px Inter, Segoe UI, sans-serif";
  // Render currency, optional FX rate/date metadata, and the estimates-only reminder at the card bottom.
  ctx.fillText(
    `AI Receipt · ${data.currency||"Unknown currency"}${data.fxRate!=null?` · FX ${data.fxRate} (${data.fxDate})`:""} · Estimates only`,
    padX,
    cardY + cardH - 18
  );

  // Create a temporary anchor element to trigger a client-side file download of the canvas PNG.
  const link = document.createElement("a");
  // Set the suggested download filename using the first 12 characters of the receipt ID.
  link.download = `ai-receipt-${data.id.slice(0, 12)}.png`;
  // Serialize the off-screen canvas image buffer into a base64 PNG data URL.
  link.href = canvas.toDataURL("image/png");
  // Programmatically click the anchor to initiate the PNG download in the browser.
  link.click();
}

// Primary React UI component that renders an interactive, itemized AI telemetry receipt
// card on screen. Why we need it: Users inspecting a live or historical inference call
// need a clear visual breakdown of model, tokens, energy, CO₂, cost, and a PNG export button.
export default function Receipt({
  receipt,
  orgName = "Organisation",
  appName = "AI Receipt",
  onDownload,
}) {
  // Handle the empty state when no receipt has been triggered or selected yet.
  if (!receipt) {
    // Render a helpful frosted placeholder card prompting the user to select or trigger an AI call.
    return (
      <div className="frost-card snow-rim">
        {/* Explanatory empty-state message styled with secondary muted text color */}
        <div style={{ fontSize: "0.86rem", color: "var(--text-secondary)" }}>
          No receipt selected yet. Trigger an AI call or select a row below to
          preview its itemized receipt.
        </div>
      </div>
    );
  }

  // Extract and normalize all receipt metrics, formatted date, and methodology metadata.
  const data = extractReceiptFields(receipt, orgName);

  // Render the full itemized receipt card: gradient header banner, responsive metric grid,
  // and bottom methodology/exchange-rate footnote.
  return (
    <div
      className="frost-card"
      style={{
        padding: 0,
        overflow: "hidden",
        border: "1px solid var(--card-border-strong)",
      }}
    >
      {/* Colorful Gradient Banner Header */}
      {/* Top branded header flex bar containing identity emblem, receipt metadata, and PNG download button */}
      <div
        style={{
          background: "var(--brand-gradient)",
          color: "#ffffff",
          padding: "1.2rem 1.4rem",
          display: "flex",
          flexWrap: "wrap",
          justifyContent: "space-between",
          alignItems: "center",
          gap: "1rem",
        }}
      >
        {/* Left group pairing the monogram emblem square with app/org/ID/timestamp text */}
        <div style={{ display: "flex", alignItems: "center", gap: "0.85rem" }}>
          {/* Frosted monogram square showing "R" for Receipt */}
          <div
            style={{
              width: "42px",
              height: "42px",
              borderRadius: "12px",
              background: "rgba(255,255,255,0.22)",
              display: "grid",
              placeItems: "center",
              fontWeight: 800,
              fontSize: "1.2rem",
            }}
          >
            R
          </div>
          {/* Vertical stack displaying app + organisation eyebrow, short receipt ID, and timestamp */}
          <div>
            {/* Uppercase eyebrow label identifying the application name and organisation */}
            <div
              style={{
                fontSize: "0.72rem",
                fontWeight: 700,
                letterSpacing: "0.09em",
                opacity: 0.92,
              }}
            >
              {appName.toUpperCase()} · {data.orgName.toUpperCase()}
            </div>
            {/* Monospace truncated receipt identifier prefixed with # */}
            <div
              className="mono"
              style={{
                fontSize: "0.95rem",
                fontWeight: 700,
                marginTop: "0.18rem",
              }}
            >
              #{data.shortId}
            </div>
            {/* Human-readable local date/time when this inference telemetry was recorded */}
            <div style={{ fontSize: "0.75rem", opacity: 0.88, marginTop: "0.1rem" }}>
              {data.formattedDate}
            </div>
          </div>
        </div>

        {/* High-contrast action button that delegates PNG export to the parent `onDownload` callback */}
        <button
          type="button"
          onClick={() => onDownload && onDownload(receipt)}
          style={{
            background: "#ffffff",
            color: "#063729",
            border: "none",
            borderRadius: "11px",
            padding: "0.62rem 1.15rem",
            fontSize: "0.85rem",
            fontWeight: 750,
            cursor: "pointer",
            boxShadow: "0 6px 18px rgba(0, 0, 0, 0.16)",
          }}
        >
          ⬇ Download receipt
        </button>
      </div>

      {/* Colorful Metric Grid Body */}
      {/* Responsive CSS grid displaying the five key telemetry KPI cards side-by-side */}
      <div
        style={{
          padding: "1.2rem 1.4rem",
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(165px, 1fr))",
          gap: "0.85rem",
        }}
      >
        {/* Card 1: AI Model used for this inference call (emerald accent) */}
        <div className="sub-stat-card carbon-accent-emerald">
          {/* Uppercase KPI category label */}
          <div className="kpi-label">Model</div>
          {/* Monospace model identifier highlighted in emerald */}
          <div
            className="mono"
            style={{
              fontSize: "1.02rem",
              fontWeight: 750,
              marginTop: "0.28rem",
              color: "var(--ice-emerald)",
            }}
          >
            {data.model}
          </div>
          {/* Subtitle clarifying the model source */}
          <div className="kpi-sub">Connected engine</div>
        </div>

        {/* Card 2: Total reported token count (prompt + completion, cyan accent) */}
        <div className="sub-stat-card carbon-accent-cyan">
          {/* Uppercase KPI category label */}
          <div className="kpi-label">Tokens</div>
          {/* Formatted total token count in monospace typography */}
          <div
            className="mono"
            style={{
              fontSize: "1.05rem",
              fontWeight: 750,
              marginTop: "0.28rem",
            }}
          >
            {fmt(data.tokens)}
          </div>
          {/* Subtitle indicating token usage was captured from telemetry */}
          <div className="kpi-sub">Captured usage</div>
        </div>

        {/* Card 3: Estimated electricity consumption in kWh and Wh (amber accent) */}
        <div className="sub-stat-card carbon-accent-amber">
          {/* Uppercase KPI category label */}
          <div className="kpi-label">Electricity</div>
          {/* Formatted energy consumption in kilowatt-hours highlighted in amber */}
          <div
            className="mono"
            style={{
              fontSize: "1.05rem",
              fontWeight: 750,
              marginTop: "0.28rem",
              color: "var(--ice-amber)",
            }}
          >
            {fmt(data.energyKwh,'kWh')}
          </div>
          {/* Subtitle converting kWh to Watt-hours, or noting unavailability when null */}
          <div className="kpi-sub">
            {data.energyKwh==null?'Estimate unavailable':fmt(data.energyKwh*1000,'Wh estimated')}
          </div>
        </div>

        {/* Card 4: Estimated carbon emissions in grams and kilograms of CO₂ (violet accent) */}
        <div className="sub-stat-card carbon-accent-violet">
          {/* Uppercase KPI category label */}
          <div className="kpi-label">Carbon Footprint (estimate)</div>
          {/* Formatted carbon emissions in grams of CO₂ highlighted in violet */}
          <div
            className="mono"
            style={{
              fontSize: "1.05rem",
              fontWeight: 750,
              marginTop: "0.28rem",
              color: "var(--ice-violet)",
            }}
          >
            {fmt(data.carbonG,'g CO₂')}
          </div>
          {/* Secondary readout expressing the same emissions in kilograms of CO₂ */}
          <div className="kpi-sub">{fmt(data.carbonKg,'kg CO₂')}</div>
        </div>

        {/* Card 5: Highlighted estimated monetary cost card with active-nav background tint */}
        <div
          className="sub-stat-card"
          style={{
            background: "var(--active-nav-bg)",
            borderColor: "var(--card-border-strong)",
          }}
        >
          {/* Uppercase KPI category label */}
          <div className="kpi-label">Estimated Cost</div>
          {/* Prominently sized formatted currency amount in emerald monospace */}
          <div
            className="mono"
            style={{
              fontSize: "1.18rem",
              fontWeight: 800,
              marginTop: "0.24rem",
              color: "var(--ice-emerald)",
            }}
          >
            {formatMoney(data.cost,data.currency)}
          </div>
          {/* Clarifying subtitle noting this is a usage estimate rather than a formal invoice */}
          <div className="kpi-sub">Estimated usage, not an invoice</div>
        </div>
      </div>
      {/* Footer note stating environmental estimation basis, currency, and optional USD/INR FX rate */}
      <p className="receipt-note">{data.basis} · Currency: {data.currency}. {data.fxRate!=null?`USD/INR ${data.fxRate} (${data.fxDate}).`:null}</p>
    </div>
  );
}