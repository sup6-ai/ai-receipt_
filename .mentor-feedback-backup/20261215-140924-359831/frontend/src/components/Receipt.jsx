import {formatMoney} from '../currency';
import React from "react";

function safeText(val, fallback = "") {
  if (val === null || val === undefined) return fallback;
  if (
    typeof val === "string" ||
    typeof val === "number" ||
    typeof val === "boolean"
  ) {
    return String(val);
  }
  return fallback;
}

export function extractReceiptFields(receipt, orgName = "Organisation") {
  const id = safeText(receipt?.id, "Unknown");
  const num = v => typeof v === 'number' && Number.isFinite(v) ? v : null;
  const input = num(receipt?.input_tokens), output = num(receipt?.output_tokens);
  const carbonG = num(receipt?.co2_g);
  const date = receipt?.at ? new Date(receipt.at) : null;
  return {id, shortId:id.slice(0,18), orgName:safeText(orgName,"Organisation"),
    model:safeText(receipt?.model,"Unknown"), tokens:input===null||output===null?null:input+output,
    energyKwh:num(receipt?.energy_kwh), carbonG, carbonKg:carbonG===null?null:carbonG/1000,
    cost:num(receipt?.estimated_cost), currency:receipt?.currency, fxRate:receipt?.fx_rate, fxDate:receipt?.fx_date,
    formattedDate:date && !Number.isNaN(date.getTime()) ? date.toLocaleString() : 'Unknown',
    basis:receipt?.details?.environment_basis || (carbonG===null?'Unavailable':'Historical estimate')};
}
const fmt = (v, unit='') => v==null?'Unknown':`${Number(v.toPrecision(6)).toLocaleString('en-IN',{maximumFractionDigits:12})}${unit?' '+unit:''}`;


function drawRoundedRect(ctx, x, y, w, h, r) {
  const radius = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + radius, y);
  ctx.arcTo(x + w, y, x + w, y + h, radius);
  ctx.arcTo(x + w, y + h, x, y + h, radius);
  ctx.arcTo(x, y + h, x, y, radius);
  ctx.arcTo(x, y, x + w, y, radius);
  ctx.closePath();
}

export function downloadCompactReceiptPng({
  receipt,
  orgName = "Organisation",
  appName = "AI Receipt",
  resolvedTheme = "light",
}) {
  if (!receipt) return;
  const data = extractReceiptFields(receipt, orgName);
  const isDark = resolvedTheme === "dark";

  const width = 680;
  const height = 740;
  const scale = 2;

  const canvas = document.createElement("canvas");
  canvas.width = width * scale;
  canvas.height = height * scale;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  ctx.scale(scale, scale);

  // Outer vibrant background frame
  const outerBg = ctx.createLinearGradient(0, 0, width, height);
  if (isDark) {
    outerBg.addColorStop(0, "#040d21");
    outerBg.addColorStop(0.5, "#0a1d42");
    outerBg.addColorStop(1, "#091836");
  } else {
    outerBg.addColorStop(0, "#d1fae5");
    outerBg.addColorStop(0.5, "#ecfdf5");
    outerBg.addColorStop(1, "#dcfce7");
  }
  ctx.fillStyle = outerBg;
  ctx.fillRect(0, 0, width, height);

  // Subtle decorative glow circles
  const glow1 = ctx.createRadialGradient(110, 90, 10, 110, 90, 220);
  glow1.addColorStop(
    0,
    isDark ? "rgba(56, 189, 248, 0.25)" : "rgba(16, 185, 129, 0.24)"
  );
  glow1.addColorStop(1, "rgba(0,0,0,0)");
  ctx.fillStyle = glow1;
  ctx.fillRect(0, 0, width, height);

  const glow2 = ctx.createRadialGradient(580, 650, 10, 580, 650, 240);
  glow2.addColorStop(
    0,
    isDark ? "rgba(129, 140, 248, 0.24)" : "rgba(132, 204, 22, 0.24)"
  );
  glow2.addColorStop(1, "rgba(0,0,0,0)");
  ctx.fillStyle = glow2;
  ctx.fillRect(0, 0, width, height);

  // Main Receipt Card
  const cardX = 36;
  const cardY = 32;
  const cardW = width - 72;
  const cardH = height - 64;

  ctx.save();
  ctx.shadowColor = isDark
    ? "rgba(2, 6, 23, 0.65)"
    : "rgba(6, 78, 59, 0.16)";
  ctx.shadowBlur = 28;
  ctx.shadowOffsetY = 12;
  drawRoundedRect(ctx, cardX, cardY, cardW, cardH, 24);
  ctx.fillStyle = isDark ? "#0b1834" : "#ffffff";
  ctx.fill();
  ctx.restore();

  drawRoundedRect(ctx, cardX, cardY, cardW, cardH, 24);
  ctx.strokeStyle = isDark
    ? "rgba(56, 189, 248, 0.35)"
    : "rgba(5, 150, 105, 0.28)";
  ctx.lineWidth = 2;
  ctx.stroke();

  // Top Gradient Banner inside Card
  const bannerH = 168;
  ctx.save();
  drawRoundedRect(ctx, cardX, cardY, cardW, cardH, 24);
  ctx.clip();

  const headerGrad = ctx.createLinearGradient(
    cardX,
    cardY,
    cardX + cardW,
    cardY + bannerH
  );
  if (isDark) {
    headerGrad.addColorStop(0, "#0284c7");
    headerGrad.addColorStop(0.55, "#2563eb");
    headerGrad.addColorStop(1, "#4f46e5");
  } else {
    headerGrad.addColorStop(0, "#059669");
    headerGrad.addColorStop(0.55, "#10b981");
    headerGrad.addColorStop(1, "#65a30d");
  }
  ctx.fillStyle = headerGrad;
  ctx.fillRect(cardX, cardY, cardW, bannerH);

  // Subtle diagonal sheen on banner
  ctx.fillStyle = "rgba(255, 255, 255, 0.08)";
  ctx.beginPath();
  ctx.moveTo(cardX + cardW * 0.55, cardY);
  ctx.lineTo(cardX + cardW, cardY);
  ctx.lineTo(cardX + cardW, cardY + bannerH);
  ctx.lineTo(cardX + cardW * 0.35, cardY + bannerH);
  ctx.closePath();
  ctx.fill();
  ctx.restore();

  // Brand Emblem Box
  const padX = cardX + 32;
  drawRoundedRect(ctx, padX, cardY + 26, 44, 44, 12);
  ctx.fillStyle = "rgba(255, 255, 255, 0.22)";
  ctx.fill();
  ctx.fillStyle = "#ffffff";
  ctx.font = "800 22px Inter, Segoe UI, sans-serif";
  ctx.fillText("R", padX + 14, cardY + 56);

  // Eyebrow & App Name
  ctx.fillStyle = "rgba(255, 255, 255, 0.9)";
  ctx.font = "700 12px Inter, Segoe UI, sans-serif";
  ctx.fillText(
    `${appName.toUpperCase()}  •  VERIFIED TELEMETRY`,
    padX + 58,
    cardY + 43
  );

  // Organisation Title
  ctx.fillStyle = "#ffffff";
  ctx.font = "800 28px Inter, Segoe UI, sans-serif";
  ctx.fillText(data.orgName, padX + 58, cardY + 74);

  // Receipt Hash & Timestamp Pill Row
  ctx.fillStyle = "rgba(255, 255, 255, 0.92)";
  ctx.font = "600 13px Consolas, monospace";
  ctx.fillText(`RECEIPT #${data.shortId}`, padX, cardY + 120);

  ctx.fillStyle = "rgba(255, 255, 255, 0.85)";
  ctx.font = "500 13px Inter, Segoe UI, sans-serif";
  ctx.fillText(data.formattedDate, padX, cardY + 142);

  // Status Pill on right of banner
  const pillW = 128;
  const pillH = 30;
  const pillX = cardX + cardW - 32 - pillW;
  const pillY = cardY + 30;
  drawRoundedRect(ctx, pillX, pillY, pillW, pillH, 15);
  ctx.fillStyle = "rgba(255, 255, 255, 0.22)";
  ctx.fill();
  ctx.fillStyle = "#ffffff";
  ctx.font = "700 12px Inter, Segoe UI, sans-serif";
  ctx.fillText("● CAPTURED", pillX + 22, pillY + 19);

  // 2x2 Color-Coded Metric Cards
  const gridTop = cardY + bannerH + 28;
  const gap = 16;
  const boxW = (cardW - 64 - gap) / 2;
  const boxH = 122;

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

  metrics.forEach((m, index) => {
    const col = index % 2;
    const row = Math.floor(index / 2);
    const bx = padX + col * (boxW + gap);
    const by = gridTop + row * (boxH + gap);

    drawRoundedRect(ctx, bx, by, boxW, boxH, 16);
    ctx.fillStyle = m.bg;
    ctx.fill();
    ctx.strokeStyle = m.border;
    ctx.lineWidth = 1.5;
    ctx.stroke();

    // Top color accent strip
    drawRoundedRect(ctx, bx + 16, by + 14, 34, 4, 2);
    ctx.fillStyle = m.accent;
    ctx.fill();

    ctx.fillStyle = isDark ? "#94a3b8" : "#475569";
    ctx.font = "700 11px Inter, Segoe UI, sans-serif";
    ctx.fillText(m.label, bx + 16, by + 36);

    ctx.fillStyle = isDark ? "#f8fafc" : "#063729";
    ctx.font = "800 22px Consolas, monospace";
    const displayVal =
      m.value.length > 18 ? `${m.value.slice(0, 17)}…` : m.value;
    ctx.fillText(displayVal, bx + 16, by + 72, boxW - 32);

    ctx.fillStyle = isDark ? "#7dd3fc" : "#4b7566";
    ctx.font = "500 12px Inter, Segoe UI, sans-serif";
    ctx.fillText(m.sub, bx + 16, by + 98);
  });

  // Perforated Receipt Divider Line
  const divY = gridTop + boxH * 2 + gap + 26;
  ctx.save();
  ctx.setLineDash([7, 7]);
  ctx.beginPath();
  ctx.moveTo(cardX + 20, divY);
  ctx.lineTo(cardX + cardW - 20, divY);
  ctx.strokeStyle = isDark
    ? "rgba(148, 163, 184, 0.35)"
    : "rgba(5, 150, 105, 0.28)";
  ctx.lineWidth = 1.5;
  ctx.stroke();
  ctx.restore();

  // Side Ticket Notches
  ctx.fillStyle = isDark ? "#081736" : "#dcfce7";
  ctx.beginPath();
  ctx.arc(cardX, divY, 12, 0, Math.PI * 2);
  ctx.fill();
  ctx.beginPath();
  ctx.arc(cardX + cardW, divY, 12, 0, Math.PI * 2);
  ctx.fill();

  // Highlighted Cost Summary Banner
  const totalBoxY = divY + 22;
  const totalBoxH = 92;
  drawRoundedRect(ctx, padX, totalBoxY, cardW - 64, totalBoxH, 18);
  const costGrad = ctx.createLinearGradient(
    padX,
    totalBoxY,
    padX + cardW - 64,
    totalBoxY + totalBoxH
  );
  if (isDark) {
    costGrad.addColorStop(0, "rgba(2, 132, 199, 0.24)");
    costGrad.addColorStop(1, "rgba(99, 102, 241, 0.24)");
  } else {
    costGrad.addColorStop(0, "#ecfdf5");
    costGrad.addColorStop(1, "#f7fee7");
  }
  ctx.fillStyle = costGrad;
  ctx.fill();
  ctx.strokeStyle = isDark
    ? "rgba(56, 189, 248, 0.42)"
    : "rgba(5, 150, 105, 0.35)";
  ctx.lineWidth = 1.5;
  ctx.stroke();

  ctx.fillStyle = isDark ? "#bae6fd" : "#2d5a4b";
  ctx.font = "700 12px Inter, Segoe UI, sans-serif";
  ctx.fillText("ESTIMATED INFERENCE COST", padX + 22, totalBoxY + 36);

  ctx.fillStyle = isDark ? "#7dd3fc" : "#558272";
  ctx.font = "500 12px Inter, Segoe UI, sans-serif";
  ctx.fillText(
    "Usage estimate, not an invoice",
    padX + 22,
    totalBoxY + 60
  );

  ctx.fillStyle = isDark ? "#38bdf8" : "#059669";
  ctx.font = "800 32px Consolas, monospace";
  const costStr = formatMoney(data.cost,data.currency);
  const costWidth = ctx.measureText(costStr).width;
  ctx.textAlign = "right";
  ctx.fillText(costStr, padX + cardW - 64 - 22, totalBoxY + 56, 180);
  ctx.textAlign = "left";

  // Bottom Authenticity Footer
  ctx.fillStyle = isDark ? "#64748b" : "#648b7c";
  ctx.font = "600 11px Inter, Segoe UI, sans-serif";
  ctx.fillText(
    `AI Receipt · ${data.currency||"Unknown currency"}${data.fxRate!=null?` · FX ${data.fxRate} (${data.fxDate})`:""} · Estimates only`,
    padX,
    cardY + cardH - 18
  );

  const link = document.createElement("a");
  link.download = `ai-receipt-${data.id.slice(0, 12)}.png`;
  link.href = canvas.toDataURL("image/png");
  link.click();
}

export default function Receipt({
  receipt,
  orgName = "Organisation",
  appName = "AI Receipt",
  onDownload,
}) {
  if (!receipt) {
    return (
      <div className="frost-card snow-rim">
        <div style={{ fontSize: "0.86rem", color: "var(--text-secondary)" }}>
          No receipt selected yet. Trigger an AI call or select a row below to
          preview its itemized receipt.
        </div>
      </div>
    );
  }

  const data = extractReceiptFields(receipt, orgName);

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
        <div style={{ display: "flex", alignItems: "center", gap: "0.85rem" }}>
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
          <div>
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
            <div style={{ fontSize: "0.75rem", opacity: 0.88, marginTop: "0.1rem" }}>
              {data.formattedDate}
            </div>
          </div>
        </div>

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
      <div
        style={{
          padding: "1.2rem 1.4rem",
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(165px, 1fr))",
          gap: "0.85rem",
        }}
      >
        <div className="sub-stat-card carbon-accent-emerald">
          <div className="kpi-label">Model</div>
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
          <div className="kpi-sub">Connected engine</div>
        </div>

        <div className="sub-stat-card carbon-accent-cyan">
          <div className="kpi-label">Tokens</div>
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
          <div className="kpi-sub">Captured usage</div>
        </div>

        <div className="sub-stat-card carbon-accent-amber">
          <div className="kpi-label">Electricity</div>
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
          <div className="kpi-sub">
            {data.energyKwh==null?'Estimate unavailable':fmt(data.energyKwh*1000,'Wh estimated')}
          </div>
        </div>

        <div className="sub-stat-card carbon-accent-violet">
          <div className="kpi-label">Carbon Footprint (estimate)</div>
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
          <div className="kpi-sub">{fmt(data.carbonKg,'kg CO₂')}</div>
        </div>

        <div
          className="sub-stat-card"
          style={{
            background: "var(--active-nav-bg)",
            borderColor: "var(--card-border-strong)",
          }}
        >
          <div className="kpi-label">Estimated Cost</div>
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
          <div className="kpi-sub">Estimated usage, not an invoice</div>
        </div>
      </div>
      <p className="receipt-note">{data.basis} · Currency: {data.currency}. {data.fxRate!=null?`USD/INR ${data.fxRate} (${data.fxDate}).`:null}</p>
    </div>
  );
}