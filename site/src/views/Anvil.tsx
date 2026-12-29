import Ridges from './Ridges';
import type { Dict } from '../i18n';
import budget from '../data/budget.generated';

export default function Anvil({ t }: { t: Dict }) {
  return (
    <div>
      <section className="hero">
        <h1>{t.anvil.title}</h1>
        <p className="lead">{t.anvil.lead}</p>
      </section>

      <section className="sec">
        <Ridges t={t} />
        <div className="stele">
          <h3>PriceABI · B8</h3>
          <div className="scroll-table" tabIndex={0} style={{ maxHeight: 'none' }}>
            <table>
              <thead>
                <tr>
                  {t.anvil.cols.map((c) => (
                    <th key={c}>{c}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {budget.map((r) => (
                  <tr key={r.target}>
                    <td className="cmd-name">{r.target}</td>
                    <td>{r.unit}</td>
                    <td>{r.area}</td>
                    <td>{r.power_mw}</td>
                    <td>{r.fmax_mhz}</td>
                    <td>
                      {r.pads_used}/{r.pads_max}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p style={{ marginTop: '1em', color: 'var(--ink-faint)', fontSize: '.86em' }}>
            {t.anvil.note}
          </p>
        </div>
      </section>
    </div>
  );
}
