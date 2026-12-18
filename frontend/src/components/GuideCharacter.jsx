/**
 * File: frontend/src/components/GuideCharacter.jsx
 * Purpose in project: Provides the interactive 4-step guided onboarding tour character
 *   docked at the bottom corner of the AI Receipt dashboard.
 * Responsibilities:
 *   - Defines the 4 sequential tour steps (`Overview`, `Carbon Footprint`, `Receipts`, `Optimisation`)
 *     and navigates the parent dashboard tab when the user advances or jumps between steps.
 *   - Renders a custom theme-adaptive SVG mascot (`BoyMascotSvg`) whose pose changes per step.
 *   - Collapses to a compact "Guide Tour" pill when minimized or skipped, and resets when `triggerKey` changes.
 */

// Import React and hooks for tracking tour visibility/step index (`useState`) and reset triggers (`useEffect`).
import React, { useEffect, useState } from "react";

// Ordered configuration array defining each step of the interactive dashboard tour.
const TOUR_STEPS = [
  // Step 1: Greets the user by name and introduces the Overview tab.
  {
    // Unique identifier for this tour step.
    id: "welcome",
    // Target dashboard tab key to activate for this step.
    tab: "overview",
    // Progress pill label shown at the top of the speech bubble.
    badge: "Step 1 of 4 · Overview",
    // Mascot arm pose ('wave' raises the right arm in greeting).
    pose: "wave",
    // Dynamic title builder personalizing the welcome message with the signed-in user's name.
    getTitle: (name) => `Hey ${name}! Welcome back 👋`,
    // Body explanation summarizing what the Overview tab shows.
    text: "I'm your AI Receipt guide. Here on Overview you can monitor live model calls, reported tokens, and your monthly budget outlook.",
    // Primary call-to-action button text pointing toward the next step.
    cta: "Show Carbon Tracker →",
  },
  // Step 2: Introduces the Carbon Footprint tab and points left toward the sidebar navigation.
  {
    id: "carbon",
    tab: "carbon",
    badge: "Step 2 of 4 · Carbon Footprint",
    pose: "point-left",
    getTitle: () => "Track Your Carbon Footprint 🌱",
    text: "Check your estimated operational CO₂ emissions, electricity usage and permitted organisation share, and export daily, weekly, or monthly reports.",
    cta: "Check Receipts →",
  },
  // Step 3: Explains itemized AI Receipts and PNG download capability.
  {
    id: "receipts",
    tab: "receipts",
    badge: "Step 3 of 4 · Receipts",
    pose: "point-left",
    getTitle: () => "Itemized AI Receipts 🧾",
    text: "Captured inference records have a compact receipt with token counts, electricity, carbon, and cost—ready to download as a PNG.",
    cta: "See Optimisation →",
  },
  // Step 4: Introduces Optimisation recommendations and switches the mascot to a celebratory pose.
  {
    id: "optimisation",
    tab: "optimisation",
    badge: "Step 4 of 4 · Optimisation",
    pose: "celebrate",
    getTitle: () => "Save Tokens & Emissions ⚡",
    text: "Review one recommendation and choose Accept or Dismiss. Accepted estimates appear on Overview.",
    cta: "Review recommendations →",
  },
];

// Decorative inline SVG mascot component whose arm pose adapts to the active tour step (`wave`, `point-left`, or `celebrate`).
function BoyMascotSvg({ pose = "wave" }) {
  // Render a scalable vector illustration styled with CSS theme variables so colours adapt to light/dark modes.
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
      {/* SVG reusable gradient definitions for the hoodie and headband */}
      <defs>
        {/* Diagonal gradient across the hoodie torso blending teal, emerald, and violet CSS tokens */}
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
        {/* Horizontal gradient across the mascot's headband */}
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
      {/* Ground shadow ellipse anchoring the mascot visually */}
      <ellipse
        cx="60"
        cy="131"
        rx="34"
        ry="6"
        fill="var(--ice-cyan)"
        opacity="0.28"
      />

      {/* Pants & Sneakers */}
      {/* Left and right trouser legs */}
      <rect x="44" y="108" width="12" height="17" rx="5" fill="#0f172a" />
      <rect x="64" y="108" width="12" height="17" rx="5" fill="#0f172a" />
      {/* Left sneaker coloured with theme teal */}
      <rect
        x="40"
        y="121"
        width="17"
        height="7"
        rx="3.5"
        fill="var(--ice-teal)"
      />
      {/* Right sneaker coloured with theme violet */}
      <rect
        x="63"
        y="121"
        width="17"
        height="7"
        rx="3.5"
        fill="var(--ice-violet)"
      />

      {/* Adaptive Hoodie Torso (Green in Light Mode, Blue in Dark Mode) */}
      {/* Rounded torso silhouette filled with the adaptive hoodie gradient */}
      <path
        d="M34 80C34 71 42 66 52 66H68C78 66 86 71 86 80V108C86 112 82 115 78 115H42C38 115 34 112 34 108V80Z"
        fill="url(#adaptiveHoodieGrad)"
      />
      {/* Leaf Badge on Chest */}
      {/* Translucent badge circle and white leaf emblem symbolizing sustainability */}
      <circle cx="60" cy="89" r="9" fill="rgba(255,255,255,0.24)" />
      <path
        d="M55 92C55 86 60 83 65 83C65 89 62 93 56 93L55 92Z"
        fill="#ffffff"
      />

      {/* Left Arm (Points toward sidebar when pose === "point-left") */}
      {/* Conditionally render either the animated pointing arm or the relaxed resting arm */}
      {pose === "point-left" ? (
        <g className="guide-arm-point">
          {/* Extended left sleeve pointing toward the sidebar */}
          <path
            d="M36 76L11 66"
            stroke="var(--ice-teal)"
            strokeWidth="10"
            strokeLinecap="round"
          />
          {/* Hand and glowing fingertip accent */}
          <circle cx="9" cy="65" r="5.5" fill="#fed7aa" />
          <circle cx="4" cy="63" r="2.5" fill="var(--ice-cyan)" />
        </g>
      ) : (
        <g>
          {/* Relaxed left arm resting at the side */}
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
      {/* Raise and animate the right arm during welcome/celebrate steps; otherwise render it at rest */}
      {pose === "wave" || pose === "celebrate" ? (
        <g className="guide-arm-wave">
          {/* Raised right sleeve */}
          <path
            d="M84 76L104 56"
            stroke="var(--ice-violet)"
            strokeWidth="10"
            strokeLinecap="round"
          />
          {/* Raised right hand */}
          <circle cx="106" cy="54" r="5.5" fill="#fed7aa" />
        </g>
      ) : (
        <g>
          {/* Relaxed right arm resting at the side */}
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
      {/* Neck connector between torso and head */}
      <rect x="54" y="59" width="12" height="10" rx="4" fill="#fdba74" />

      {/* Head */}
      {/* Circular face base */}
      <circle cx="60" cy="40" r="23" fill="#fed7aa" />

      {/* Hair + Sprout Accent */}
      {/* Stylized hair silhouette across the top of the head */}
      <path
        d="M37 37C37 22 47 13 61 13C74 13 83 22 83 35C78 28 71 25 61 25C51 25 43 29 37 37Z"
        fill="#1e1b4b"
      />
      {/* Small eco-sprout stem and two leaves growing from the top of the hair */}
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
      {/* Gradient headband across the forehead */}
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
      {/* Dark pupils with small white specular highlights */}
      <circle cx="51" cy="44" r="2.7" fill="#0f172a" />
      <circle cx="69" cy="44" r="2.7" fill="#0f172a" />
      <circle cx="52" cy="43" r="0.9" fill="#ffffff" />
      <circle cx="70" cy="43" r="0.9" fill="#ffffff" />

      {/* Rosy cheeks */}
      {/* Soft coral cheek ellipses */}
      <ellipse cx="45" cy="48" rx="3" ry="1.6" fill="#fb7185" opacity="0.4" />
      <ellipse cx="75" cy="48" rx="3" ry="1.6" fill="#fb7185" opacity="0.4" />

      {/* Smile */}
      {/* Curved smile stroke */}
      <path
        d="M54 50C56.5 53.5 63.5 53.5 66 50"
        stroke="#0f172a"
        strokeWidth="2.2"
        strokeLinecap="round"
      />
    </svg>
  );
}

// Main exported GuideCharacter component accepting display `userName`, tab-switching callback `onNavigateTab`, and reset key `triggerKey`.
export default function GuideCharacter({
  userName = "there",
  onNavigateTab,
  triggerKey = "",
}) {
  // Start collapsed as a compact pill (`minimized = true`) at the first tour step (`stepIndex = 0`).
  const [minimized, setMinimized] = useState(true);
  const [stepIndex, setStepIndex] = useState(0);

  // Reset the tour back to step 0 and minimized state whenever `triggerKey` (e.g. login/user session) changes.
  useEffect(() => {
    setStepIndex(0);
    setMinimized(true);
  }, [triggerKey]);

  // Look up the active step object, falling back safely to step 0 if `stepIndex` is out of bounds.
  const currentStep = TOUR_STEPS[stepIndex] || TOUR_STEPS[0];

  // Advance to the next step and sync the dashboard tab, or minimize the guide once the final step finishes.
  const handleNext = () => {
    // Check if there is another tour step after the current one.
    if (stepIndex < TOUR_STEPS.length - 1) {
      // Compute and store the next step index.
      const nextIdx = stepIndex + 1;
      setStepIndex(nextIdx);
      // If the parent provided a tab navigation handler, switch the dashboard to that step's tab.
      if (onNavigateTab) {
        onNavigateTab(TOUR_STEPS[nextIdx].tab);
      }
    } else {
      // On the last step, minimize the tour back to its pill button.
      setMinimized(true);
    }
  };

  // Return to the previous step and switch the dashboard tab accordingly.
  const handleBack = () => {
    // Prevent stepping before index 0.
    if (stepIndex > 0) {
      // Compute and store the previous step index.
      const prevIdx = stepIndex - 1;
      setStepIndex(prevIdx);
      // Sync the parent dashboard tab to the previous step's tab.
      if (onNavigateTab) {
        onNavigateTab(TOUR_STEPS[prevIdx].tab);
      }
    }
  };

  // Reopen the tour from step 0 and navigate the dashboard back to the Overview tab.
  const handleReopen = () => {
    // Reset to the welcome step and expand the speech bubble.
    setStepIndex(0);
    setMinimized(false);
    // Navigate to Overview so step 1 matches the visible screen.
    if (onNavigateTab) {
      onNavigateTab("overview");
    }
  };

  // When minimized, render only the floating compact "Guide Tour" pill button.
  if (minimized) {
    return (
      <button
        type="button"
        className="guide-minimized-pill"
        onClick={handleReopen}
        title="Open dashboard tour"
        aria-label="Open dashboard guide"
      >
        {/* Compass icon badge */}
        <span className="guide-mini-avatar" aria-hidden="true">
          🧭
        </span>
        {/* Button label */}
        <span>Guide Tour</span>
      </button>
    );
  }

  // When expanded, render the speech bubble card alongside the clickable mascot SVG.
  return (
    <aside
      className="guide-dock"
      role="region"
      aria-label="Interactive dashboard guide"
    >
      {/* Frosted glass speech bubble containing step badge, title, copy, pagination dots, and navigation buttons */}
      <div className="guide-bubble frost-card snow-rim">
        {/* Top bar with current step badge and minimize ("✕") button */}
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

        {/* Step headline (personalized on step 1) and explanatory paragraph */}
        <div className="guide-title">{currentStep.getTitle(userName)}</div>
        <p className="guide-text">{currentStep.text}</p>

        {/* Interactive step indicator dots allowing direct jumps to any tour step */}
        <div className="guide-dots">
          {TOUR_STEPS.map((st, idx) => (
            <button
              key={st.id}
              type="button"
              aria-label={`Go to ${st.badge}`}
              className={`guide-dot ${idx === stepIndex ? "active" : ""}`}
              onClick={() => {
                // Jump directly to the clicked step and switch the active dashboard tab.
                setStepIndex(idx);
                if (onNavigateTab) onNavigateTab(st.tab);
              }}
            />
          ))}
        </div>

        {/* Footer controls: Skip (on step 0) or Back (on steps > 0), plus Next/CTA button */}
        <div className="guide-actions">
          {/* Show Back after step 0, or Skip on the first step */}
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

          {/* Primary CTA button advancing to the next tour step */}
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

      {/* Clickable mascot wrapper that also advances the tour when clicked */}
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