import React from "react";

interface IconProps {
  name: string;
  size?: number;
  className?: string;
}

export const Icon: React.FC<IconProps> = ({ name, size = 17, className }) => {
  const common = {
    width: size,
    height: size,
    viewBox: "0 0 20 20",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 1.75,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
    className,
  };

  switch (name) {
    case "ov":
      return (
        <svg {...common}>
          <rect x="2.5" y="2.5" width="6.5" height="6.5" rx="1.7" />
          <rect x="11" y="2.5" width="6.5" height="6.5" rx="1.7" />
          <rect x="2.5" y="11" width="6.5" height="6.5" rx="1.7" />
          <rect x="11" y="11" width="6.5" height="6.5" rx="1.7" />
        </svg>
      );
    case "slots":
      return (
        <svg {...common}>
          <rect x="2.5" y="3" width="4" height="14" rx="1.3" />
          <rect x="8" y="3" width="4" height="14" rx="1.3" />
          <rect x="13.5" y="3" width="4" height="14" rx="1.3" />
        </svg>
      );
    case "hw":
      return (
        <svg {...common}>
          <rect x="5" y="5" width="10" height="10" rx="2" />
          <rect x="8" y="8" width="4" height="4" rx="0.6" />
          <path d="M8 2.5V5M12 2.5V5M8 15v2.5M12 15v2.5M2.5 8H5M2.5 12H5M15 8h2.5M15 12h2.5" />
        </svg>
      );
    case "eng":
      return (
        <svg {...common}>
          <circle cx="10" cy="10" r="3" />
          <path d="M10 2.5v2M10 15.5v2M2.5 10h2M15.5 10h2M4.7 4.7l1.4 1.4M13.9 13.9l1.4 1.4M15.3 4.7l-1.4 1.4M6.1 13.9l-1.4 1.4" />
        </svg>
      );
    case "models":
      return (
        <svg {...common}>
          <path d="M10 2.5L17 6.3v7.4L10 17.5 3 13.7V6.3L10 2.5Z" />
          <path d="M3 6.3L10 10l7-3.7M10 10v7.5" />
        </svg>
      );
    case "run":
      return (
        <svg {...common}>
          <path d="M10 16.5A6.5 6.5 0 1 1 16.5 10" />
          <path d="M10 10l3.8-3.8" />
          <circle cx="10" cy="10" r="1.4" fill="currentColor" stroke="none" />
          <path d="M13 15.5h4.5M15.25 13.25v4.5" />
        </svg>
      );
    case "chat":
      return (
        <svg {...common}>
          <path d="M3.5 5.2A2.2 2.2 0 0 1 5.7 3h8.6a2.2 2.2 0 0 1 2.2 2.2v6.6a2.2 2.2 0 0 1-2.2 2.2H8.5L4.3 17v-3h-.8a2.2 2.2 0 0 1 0-4.4V5.2Z" />
        </svg>
      );
    case "svc":
      return (
        <svg {...common}>
          <path d="M2.5 10h3l2-5 3 10 2-5h5" />
        </svg>
      );
    case "set":
      return (
        <svg {...common}>
          <path d="M3 5.5h14M3 10h14M3 14.5h14" />
          <circle cx="7" cy="5.5" r="1.8" fill="var(--bg-sidebar)" />
          <circle cx="13" cy="10" r="1.8" fill="var(--bg-sidebar)" />
          <circle cx="8.5" cy="14.5" r="1.8" fill="var(--bg-sidebar)" />
        </svg>
      );
    case "play":
      return (
        <svg {...common}>
          <path d="M6 4.5l10 5.5-10 5.5V4.5Z" fill="currentColor" stroke="none" />
        </svg>
      );
    case "stop":
      return (
        <svg {...common}>
          <rect x="5" y="5" width="10" height="10" rx="2" fill="currentColor" stroke="none" />
        </svg>
      );
    case "plug":
      return (
        <svg {...common}>
          <path d="M7.5 3v3.5M12.5 3v3.5M5.5 6.5h9v2.2a4.5 4.5 0 0 1-9 0V6.5ZM10 13.2V17" />
        </svg>
      );
    case "download":
      return (
        <svg {...common}>
          <path d="M10 3.2v9.3M6.5 9.3L10 12.8l3.5-3.5M3.5 15.8h13" />
        </svg>
      );
    case "refresh":
      return (
        <svg {...common}>
          <path d="M16 10a6 6 0 1 1-1.6-4.1M16 3.5v3.2h-3.2" />
        </svg>
      );
    case "copy":
      return (
        <svg {...common}>
          <rect x="7" y="7" width="9.5" height="9.5" rx="1.8" />
          <path d="M13 7V5.3A1.8 1.8 0 0 0 11.2 3.5H5.3A1.8 1.8 0 0 0 3.5 5.3v5.9A1.8 1.8 0 0 0 5.3 13H7" />
        </svg>
      );
    case "folder":
      return (
        <svg {...common}>
          <path d="M2.8 5.5A1.8 1.8 0 0 1 4.6 3.7h3.2l1.6 1.8h6a1.8 1.8 0 0 1 1.8 1.8v7.2a1.8 1.8 0 0 1-1.8 1.8H4.6a1.8 1.8 0 0 1-1.8-1.8V5.5Z" />
        </svg>
      );
    case "logo":
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none">
          <path d="M12 2.5L20 7v10l-8 4.5L4 17V7l8-4.5Z" stroke="currentColor" strokeWidth="2.1" strokeLinejoin="round" />
          <path d="M12 7.2L16.2 9.6v4.8L12 16.8l-4.2-2.4V9.6L12 7.2Z" fill="currentColor" />
        </svg>
      );
    default:
      return (
        <svg {...common}>
          <circle cx="10" cy="10" r="6" />
        </svg>
      );
  }
};
