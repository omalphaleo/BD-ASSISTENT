/**
 * The four-square Microsoft mark used on the Connect buttons (task T-548).
 *
 * Needed so the "Connect Outlook / Admin Mailbox" buttons show the sign-in provider like the
 * design. Decorative only (aria-hidden): the button text carries the meaning. `mono` draws it in
 * the button's text colour, for use on the teal primary button.
 */

const COLOURS = ["#f25022", "#7fba00", "#00a4ef", "#ffb900"] as const;
const POSITIONS = [
  [0, 0],
  [9, 0],
  [0, 9],
  [9, 9],
] as const;

/** Renders the logo at 18px. */
export default function MicrosoftLogo({ mono = false }: Readonly<{ mono?: boolean }>) {
  return (
    <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true" focusable="false" style={{ marginRight: 8 }}>
      {POSITIONS.map(([x, y], index) => (
        <rect key={index} x={x} y={y} width="8" height="8" fill={mono ? "currentColor" : COLOURS[index]} />
      ))}
    </svg>
  );
}
