export function BrushArrow({ direction = 'right' }: { direction?: 'right' | 'down' | 'left' }) {
  const down = direction === 'down';
  const turn = down ? 'translate(24 0) rotate(90)' : direction === 'left' ? 'translate(64 0) scale(-1 1)' : undefined;
  return (
    <svg className={'brush-arrow ' + direction} viewBox={down ? '0 0 24 64' : '0 0 64 24'}
      fill="currentColor" aria-hidden="true">
      <g transform={turn}>
        <path d="M1 12C9 10.4 18 10.7 30 11L60 11.35V12.65L30 13C18 13.3 9 13.6 1 12Z" />
        <path d="M49 1.5Q54 8.5 63 12Q54 15.5 49 22.5Q50 17.5 58.5 12Q50 6.5 49 1.5Z" />
      </g>
    </svg>
  );
}

export function Sky({ night }: { night: boolean }) {
  return (
    <svg className="sky" viewBox="0 0 32 32" fill="currentColor" aria-hidden="true">
      {night ? (
        <>
          <path d="M16 8C27 7 27 24 16 24C6 25 5 10 15 9C7 12 9 23 16 22C24 22 24 10 16 8Z" />
          <path d="M16 0Q18 4 16 6Q14 5 16 0ZM16 26Q18 28 16 32Q14 29 16 26Z
            M0 16Q5 14 6 16Q4 18 0 16ZM26 16Q28 14 32 16Q29 18 26 16Z
            M5 5Q10 7 9 9Q7 10 5 5ZM23 23Q26 23 27 27Q23 26 23 23Z
            M5 27Q6 23 9 23Q9 26 5 27ZM23 9Q22 7 27 5Q25 10 23 9Z" />
        </>
      ) : (
        <>
          <path fillRule="evenodd" d="M15 2C-3 8 2 32 20 29C25 28 30 22 30 17C17 25 8 12 15 2ZM11 6C8 16 18 25 27 20C18 36-2 18 11 6Z" />
          <path d="M23 3Q23 8 28 8Q23 9 23 14Q22 9 18 8Q22 8 23 3Z" />
        </>
      )}
    </svg>
  );
}
