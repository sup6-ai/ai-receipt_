import React, { useEffect, useState } from "react";

const TOUR_STEPS = [
  {
    id: "welcome",
    tab: "overview",
    badge: "Step 1 of 4 · Overview",
    pose: "wave",
    getTitle: (name) => `Hey ${name}! Welcome back 👋`,
    text: "I'm your AI Receipt guide. Here on Overview you can monitor live model calls, reported tokens, and your monthly budget outlook.",
    cta: "Show Carbon Tracker →",
  },
  {
    id: "carbon",
    tab: "carbon",
    badge: "Step 2 of 4 · Carbon Footprint",
    pose: "point-left",
    getTitle: () => "Track Your Carbon Footprint 🌱",
    text: "Check your estimated operational CO₂ emissions, electricity usage and permitted organisation share, and export daily, weekly, or monthly reports.",
    cta: "Check Receipts →",
  },
  {
    id: "receipts",
    tab: "receipts",
    badge: "Step 3 of 4 · Receipts",
    pose: "point-left",
    getTitle: () => "Itemized AI Receipts 🧾",
    text: "Captured inference records have a compact receipt with token counts, electricity, carbon, and cost—ready to download as a PNG.",
    cta: "See Optimisation →",
  },
  {
    id: "optimisation",
    tab: "optimisation",
    badge: "Step 4 of 4 · Optimisation",
    pose: "celebrate",
    getTitle: () => "Save Tokens & Emissions ⚡",
    text: "Review recorded optimisation recommendations and their estimated comparisons—and use the top-right icons anytime to switch theme or background effects!",
    cta: "Got it, thanks! ✓",
  },
];

function BoyMascotSvg({ pose = "wave" }) {
  return (
    <svg
      width="84"
      height="96"
      viewBox="0 0 120 138"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className="guide-boy-svg"
      aria-hidden="true"
    >
      <defs>
        <linearGradient
          id="adaptiveHoodieGrad"
          x1="25"
          y1="68"
          x2="95"
          y2="132"
          gradientUnits="userSpaceOnUse"
        >
          <stop offset="0%" stopColor="var(--ice-teal)" />
          <stop offset="55%" stopColor="var(--ice-emerald)" />
          <stop offset="100%" stopColor="var(--ice-violet)" />
        </linearGradient>
        <linearGradient
          id="adaptiveBandGrad"
          x1="36"
          y1="30"
          x2="84"
          y2="42"
          gradientUnits="userSpaceOnUse"
        >
          <stop offset="0%" stopColor="var(--ice-cyan)" />
          <stop offset="100%" stopColor="var(--ice-violet)" />
        </linearGradient>
      </defs>

      {/* Soft glow beneath feet */}
      <ellipse
        cx="60"
        cy="131"
        rx="34"
        ry="6"
        fill="var(--ice-cyan)"
        opacity="0.28"
      />

      {/* Pants & Sneakers */}
      <rect x="44" y="108" width="12" height="17" rx="5" fill="#0f172a" />
      <rect x="64" y="108" width="12" height="17" rx="5" fill="#0f172a" />
      <rect
        x="40"
        y="121"
        width="17"
        height="7"
        rx="3.5"
        fill="var(--ice-teal)"
      />
      <rect
        x="63"
        y="121"
        width="17"
        height="7"
        rx="3.5"
        fill="var(--ice-violet)"
      />

      {/* Adaptive Hoodie Torso (Green in Light Mode, Blue in Dark Mode) */}
      <path
        d="M34 80C34 71 42 66 52 66H68C78 66 86 71 86 80V108C86 112 82 115 78 115H42C38 115 34 112 34 108V80Z"
        fill="url(#adaptiveHoodieGrad)"
      />
      {/* Leaf Badge on Chest */}
      <circle cx="60" cy="89" r="9" fill="rgba(255,255,255,0.24)" />
      <path
        d="M55 92C55 86 60 83 65 83C65 89 62 93 56 93L55 92Z"
        fill="#ffffff"
      />

      {/* Left Arm (Points toward sidebar when pose === "point-left") */}
      {pose === "point-left" ? (
        <g className="guide-arm-point">
          <path
            d="M36 76L11 66"
            stroke="var(--ice-teal)"
            strokeWidth="10"
            strokeLinecap="round"
          />
          <circle cx="9" cy="65" r="5.5" fill="#fed7aa" />
          <circle cx="4" cy="63" r="2.5" fill="var(--ice-cyan)" />
        </g>
      ) : (
        <g>
          <path
            d="M36 77L26 98"
            stroke="var(--ice-teal)"
            strokeWidth="10"
            strokeLinecap="round"
          />
          <circle cx="25" cy="100" r="5" fill="#fed7aa" />
        </g>
      )}

      {/* Right Arm (Waves on welcome or celebrates) */}
      {pose === "wave" || pose === "celebrate" ? (
        <g className="guide-arm-wave">
          <path
            d="M84 76L104 56"
            stroke="var(--ice-violet)"
            strokeWidth="10"
            strokeLinecap="round"
          />
          <circle cx="106" cy="54" r="5.5" fill="#fed7aa" />
        </g>
      ) : (
        <g>
          <path
            d="M84 77L94 98"
            stroke="var(--ice-violet)"
            strokeWidth="10"
            strokeLinecap="round"
          />
          <circle cx="95" cy="100" r="5" fill="#fed7aa" />
        </g>
      )}

      {/* Neck */}
      <rect x="54" y="59" width="12" height="10" rx="4" fill="#fdba74" />

      {/* Head */}
      <circle cx="60" cy="40" r="23" fill="#fed7aa" />

      {/* Hair + Sprout Accent */}
      <path
        d="M37 37C37 22 47 13 61 13C74 13 83 22 83 35C78 28 71 25 61 25C51 25 43 29 37 37Z"
        fill="#1e1b4b"
      />
      <path
        d="M60 14V7"
        stroke="var(--ice-emerald)"
        strokeWidth="2.5"
        strokeLinecap="round"
      />
      <path
        d="M60 8C60 4 65 3 68 4C67 8 63 9 60 8Z"
        fill="var(--ice-teal)"
      />
      <path
        d="M60 9C60 5 55 4 52 5C53 9 57 10 60 9Z"
        fill="var(--ice-violet)"
      />

      {/* Headband */}
      <rect
        x="40"
        y="31"
        width="40"
        height="6"
        rx="3"
        fill="url(#adaptiveBandGrad)"
        opacity="0.92"
      />

      {/* Eyes & Friendly Smile */}
      <circle cx="51" cy="44" r="2.7" fill="#0f172a" />
      <circle cx="69" cy="44" r="2.7" fill="#0f172a" />
      <circle cx="52" cy="43" r="0.9" fill="#ffffff" />
      <circle cx="70" cy="43" r="0.9" fill="#ffffff" />

      {/* Rosy cheeks */}
      <ellipse cx="45" cy="48" rx="3" ry="1.6" fill="#fb7185" opacity="0.4" />
      <ellipse cx="75" cy="48" rx="3" ry="1.6" fill="#fb7185" opacity="0.4" />

      {/* Smile */}
      <path
        d="M54 50C56.5 53.5 63.5 53.5 66 50"
        stroke="#0f172a"
        strokeWidth="2.2"
        strokeLinecap="round"
      />
    </svg>
  );
}

export default function GuideCharacter({
  userName = "there",
  onNavigateTab,
  triggerKey = "",
}) {
  const [minimized, setMinimized] = useState(true);
  const [stepIndex, setStepIndex] = useState(0);

  useEffect(() => {
    setStepIndex(0);
    setMinimized(true);
  }, [triggerKey]);

  const currentStep = TOUR_STEPS[stepIndex] || TOUR_STEPS[0];

  const handleNext = () => {
    if (stepIndex < TOUR_STEPS.length - 1) {
      const nextIdx = stepIndex + 1;
      setStepIndex(nextIdx);
      if (onNavigateTab) {
        onNavigateTab(TOUR_STEPS[nextIdx].tab);
      }
    } else {
      setMinimized(true);
    }
  };

  const handleBack = () => {
    if (stepIndex > 0) {
      const prevIdx = stepIndex - 1;
      setStepIndex(prevIdx);
      if (onNavigateTab) {
        onNavigateTab(TOUR_STEPS[prevIdx].tab);
      }
    }
  };

  const handleReopen = () => {
    setStepIndex(0);
    setMinimized(false);
    if (onNavigateTab) {
      onNavigateTab("overview");
    }
  };

  if (minimized) {
    return (
      <button
        type="button"
        className="guide-minimized-pill"
        onClick={handleReopen}
        title="Open dashboard tour"
        aria-label="Open dashboard guide"
      >
        <span className="guide-mini-avatar" aria-hidden="true">
          🧭
        </span>
        <span>Guide Tour</span>
      </button>
    );
  }

  return (
    <aside
      className="guide-dock"
      role="region"
      aria-label="Interactive dashboard guide"
    >
      <div className="guide-bubble frost-card snow-rim">
        <div className="guide-bubble-header">
          <span className="guide-step-pill">{currentStep.badge}</span>
          <button
            type="button"
            className="guide-close-btn"
            onClick={() => setMinimized(true)}
            title="Minimize guide"
            aria-label="Minimize guide"
          >
            ✕
          </button>
        </div>

        <div className="guide-title">{currentStep.getTitle(userName)}</div>
        <p className="guide-text">{currentStep.text}</p>

        <div className="guide-dots">
          {TOUR_STEPS.map((st, idx) => (
            <button
              key={st.id}
              type="button"
              aria-label={`Go to ${st.badge}`}
              className={`guide-dot ${idx === stepIndex ? "active" : ""}`}
              onClick={() => {
                setStepIndex(idx);
                if (onNavigateTab) onNavigateTab(st.tab);
              }}
            />
          ))}
        </div>

        <div className="guide-actions">
          {stepIndex > 0 ? (
            <button
              type="button"
              className="btn-ghost"
              style={{ padding: "0.42rem 0.75rem", fontSize: "0.8rem" }}
              onClick={handleBack}
            >
              ← Back
            </button>
          ) : (
            <button
              type="button"
              className="btn-ghost"
              style={{ padding: "0.42rem 0.75rem", fontSize: "0.8rem" }}
              onClick={() => setMinimized(true)}
            >
              Skip
            </button>
          )}

          <button
            type="button"
            className="btn-ice"
            style={{ padding: "0.45rem 0.85rem", fontSize: "0.8rem" }}
            onClick={handleNext}
          >
            {currentStep.cta}
          </button>
        </div>
      </div>

      <div
        className="guide-character-wrap"
        onClick={handleNext}
        title="Click for the next tip"
      >
        <BoyMascotSvg pose={currentStep.pose} />
      </div>
    </aside>
  );
}