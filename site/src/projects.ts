// The three previews have distinct origins. Published sites share one.
const local = ['localhost', '127.0.0.1'].includes(location.hostname)
  && ['4173', '4174', '4175'].includes(location.port);

function origin(port: number) {
  return local ? `http://${location.hostname}:${port}` : 'https://openxirang.github.io';
}

export const projects = {
  world: `${origin(4175)}/`,
  xirang: `${origin(4173)}/xirang/`,
  shoumu: `${origin(4174)}/shoumu/`,
};
