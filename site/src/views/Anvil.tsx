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
          <div className="scroll-table estimates">
            <table>
              <thead>
                <tr>
                  {t.anvil.cols.map((c) => (
                    <th key={c} scope="col">{c}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {budget.map((r) => (
                  <tr key={r.target}>
                    {[r.target, r.unit, r.area, r.power_mw, r.fmax_mhz, r.pads_used + '/' + r.pads_max].map((value, i) => (
                      <td key={t.anvil.cols[i]} data-label={t.anvil.cols[i]} className={i === 0 ? 'cmd-name' : undefined}>
                        {value}
                      </td>
                    ))}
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
