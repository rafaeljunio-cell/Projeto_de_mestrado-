import React, { useMemo } from 'react';
import { SorfRecord } from '../types/sorf';
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  Cell,
} from 'recharts';
import { Dna, BookOpen, Leaf, ShieldCheck, Layers, Activity, Ruler, FlaskConical } from 'lucide-react';

interface SummaryDashboardProps {
  data: SorfRecord[];
}

interface CountItem {
  name: string;
  total: number;
}

const isNa = (v: unknown) => v === undefined || v === null || v === '' || String(v).toUpperCase() === 'NA';
const fmt = (n: number) => n.toLocaleString('pt-BR');

function countBy(data: SorfRecord[], field: string, limit = 15): CountItem[] {
  const m = new Map<string, number>();
  data.forEach((r) => {
    const v = isNa(r[field]) ? 'Não informado' : String(r[field]);
    m.set(v, (m.get(v) || 0) + 1);
  });
  return Array.from(m.entries())
    .map(([name, total]) => ({ name, total }))
    .sort((a, b) => b.total - a.total)
    .slice(0, limit);
}

const LENGTH_BINS: [number, number][] = [
  [1, 10], [11, 20], [21, 30], [31, 40], [41, 50], [51, 60], [61, 70], [71, 80], [81, 90], [91, 100], [101, 100000],
];

const ChartCard: React.FC<{
  title: string;
  subtitle: string;
  icon: React.ReactNode;
  children: React.ReactNode;
  height?: string;
}> = ({ title, subtitle, icon, children, height = 'h-72' }) => (
  <div className="bg-white p-6 rounded-2xl border border-slate-200 shadow-xs">
    <div className="pb-3 border-b border-slate-100 mb-4">
      <h3 className="text-base font-bold text-slate-900 flex items-center gap-2">
        {icon}
        {title}
      </h3>
      <p className="text-xs text-slate-500">{subtitle}</p>
    </div>
    <div className={`${height} w-full`}>{children}</div>
  </div>
);

const HorizontalBars: React.FC<{ items: CountItem[]; color: string; italic?: boolean }> = ({ items, color, italic }) => (
  <ResponsiveContainer width="100%" height="100%">
    <BarChart data={items} layout="vertical" margin={{ top: 5, right: 30, left: 10, bottom: 5 }}>
      <CartesianGrid strokeDasharray="3 3" horizontal={false} stroke="#e2e8f0" />
      <XAxis type="number" tick={{ fontSize: 11 }} />
      <YAxis
        type="category"
        dataKey="name"
        width={170}
        tick={{ fontSize: 11, fill: '#334155', fontStyle: italic ? 'italic' : 'normal' }}
      />
      <Tooltip formatter={(val: any) => [fmt(Number(val)), 'sORFs']} contentStyle={{ borderRadius: '8px', fontSize: '12px' }} />
      <Bar dataKey="total" fill={color} radius={[0, 4, 4, 0]} />
    </BarChart>
  </ResponsiveContainer>
);

export const SummaryDashboard: React.FC<SummaryDashboardProps> = ({ data }) => {
  const stats = useMemo(() => {
    const articles = new Set(data.map((r) => r.artigo));
    const species = new Set(data.map((r) => r.species).filter((s) => !isNa(s)));
    const qc = { ok: 0, aviso: 0, erro: 0 };
    let withMs = 0;
    let withFunctional = 0;
    data.forEach((r) => {
      if (r.status_qc === 'ok' || r.status_qc === 'aviso' || r.status_qc === 'erro') qc[r.status_qc] += 1;
      const ev = String(r.evidence || '');
      if (/\bMS\b|Protein detection/.test(ev)) withMs += 1;
      if (/Functional/.test(ev)) withFunctional += 1;
    });
    const lengths = LENGTH_BINS.map(([a, b]) => ({
      name: b > 1000 ? '> 100' : `${a}–${b}`,
      total: data.filter((r) => {
        const n = Number(r.aa_orf_length);
        return !isNaN(n) && n >= a && n <= b;
      }).length,
    }));
    return {
      articles: articles.size,
      species: species.size,
      qc,
      hasQc: qc.ok + qc.aviso + qc.erro > 0,
      withMs,
      withFunctional,
      lengths,
      byArticle: countBy(data, 'artigo', 50).sort((a, b) => a.name.localeCompare(b.name)),
      byType: countBy(data, 'orf_type'),
      byEvidence: countBy(data, 'evidence'),
      bySpecies: countBy(data, 'species'),
    };
  }, [data]);

  const pct = (n: number) => (data.length ? ((n / data.length) * 100).toFixed(1) : '0');

  return (
    <div className="space-y-6">

      {/* Cards principais */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="bg-white p-5 rounded-2xl border border-slate-200 shadow-xs flex items-center justify-between">
          <div>
            <span className="text-xs font-semibold text-slate-500 uppercase tracking-wider block mb-1">Total de sORFs</span>
            <div className="flex items-baseline gap-2">
              <span className="text-2xl font-bold text-slate-900">{fmt(data.length)}</span>
              <span className="text-xs text-slate-500">registros no banco</span>
            </div>
            <div className="mt-2 text-xs text-slate-600">
              {fmt(stats.articles)} artigos · <span className="italic">{fmt(stats.species)} espécies</span>
            </div>
          </div>
          <div className="w-12 h-12 rounded-xl bg-slate-100 flex items-center justify-center text-slate-700">
            <Dna className="w-6 h-6" />
          </div>
        </div>

        <div className="bg-white p-5 rounded-2xl border border-slate-200 shadow-xs flex items-center justify-between">
          <div>
            <span className="text-xs font-semibold text-slate-500 uppercase tracking-wider block mb-1">Com evidência proteica</span>
            <div className="flex items-baseline gap-2">
              <span className="text-2xl font-bold text-emerald-700">{pct(stats.withMs)}%</span>
              <span className="text-xs text-slate-500">({fmt(stats.withMs)} sORFs)</span>
            </div>
            <div className="mt-2 text-xs text-slate-600">MS ou detecção de proteína</div>
          </div>
          <div className="w-12 h-12 rounded-xl bg-emerald-50 text-emerald-600 flex items-center justify-center">
            <FlaskConical className="w-6 h-6" />
          </div>
        </div>

        <div className="bg-white p-5 rounded-2xl border border-slate-200 shadow-xs flex items-center justify-between">
          <div>
            <span className="text-xs font-semibold text-slate-500 uppercase tracking-wider block mb-1">Com ensaio funcional</span>
            <div className="flex items-baseline gap-2">
              <span className="text-2xl font-bold text-blue-900">{fmt(stats.withFunctional)}</span>
              <span className="text-xs text-slate-500">sORFs ({pct(stats.withFunctional)}%)</span>
            </div>
            <div className="mt-2 text-xs text-slate-600">Peptídeo sintético, mutante, superexpressão...</div>
          </div>
          <div className="w-12 h-12 rounded-xl bg-blue-50 text-blue-600 flex items-center justify-center">
            <Activity className="w-6 h-6" />
          </div>
        </div>

        <div className="bg-white p-5 rounded-2xl border border-slate-200 shadow-xs flex items-center justify-between">
          <div>
            <span className="text-xs font-semibold text-slate-500 uppercase tracking-wider block mb-1">Validação automática</span>
            {stats.hasQc ? (
              <>
                <div className="flex items-baseline gap-2">
                  <span className="text-2xl font-bold text-slate-900">{pct(stats.qc.ok)}%</span>
                  <span className="text-xs text-slate-500">sem pendências</span>
                </div>
                <div className="flex items-center gap-3 mt-2 text-xs">
                  <span className="text-amber-700 font-medium">Aviso: {fmt(stats.qc.aviso)}</span>
                  <span className="text-slate-300">|</span>
                  <span className="text-red-700 font-medium">Revisar: {fmt(stats.qc.erro)}</span>
                </div>
              </>
            ) : (
              <div className="text-xs text-slate-500 mt-1">Ainda sem qc.csv publicado pelo pipeline</div>
            )}
          </div>
          <div className="w-12 h-12 rounded-xl bg-amber-50 text-amber-600 flex items-center justify-center">
            <ShieldCheck className="w-6 h-6" />
          </div>
        </div>
      </div>

      {/* Por artigo e por espécie */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <ChartCard
          title="sORFs por Artigo"
          subtitle="Quantos registros cada publicação trouxe para o banco"
          icon={<BookOpen className="w-5 h-5 text-emerald-600" />}
        >
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={stats.byArticle} margin={{ top: 10, right: 10, left: 0, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
              <XAxis dataKey="name" tick={{ fontSize: 12 }} />
              <YAxis tick={{ fontSize: 11 }} />
              <Tooltip formatter={(val: any) => [fmt(Number(val)), 'sORFs']} contentStyle={{ borderRadius: '8px', fontSize: '12px' }} />
              <Bar dataKey="total" fill="#10b981" radius={[4, 4, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </ChartCard>

        <ChartCard
          title="sORFs por Espécie"
          subtitle="Distribuição taxonômica dos registros"
          icon={<Leaf className="w-5 h-5 text-emerald-600" />}
        >
          <HorizontalBars items={stats.bySpecies} color="#059669" italic />
        </ChartCard>
      </div>

      {/* Por tipo e por evidência */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <ChartCard
          title="Tipo de sORF (orf_type)"
          subtitle="Classificação padronizada pelo vocabulário controlado do pipeline"
          icon={<Layers className="w-5 h-5 text-emerald-600" />}
        >
          <HorizontalBars items={stats.byType} color="#3b82f6" />
        </ChartCard>

        <ChartCard
          title="Evidência Experimental"
          subtitle="Combinação de métodos que sustentam cada sORF"
          icon={<Activity className="w-5 h-5 text-emerald-600" />}
        >
          <HorizontalBars items={stats.byEvidence} color="#f97316" />
        </ChartCard>
      </div>

      {/* Tamanho do peptídeo */}
      <ChartCard
        title="Tamanho do Peptídeo (aa)"
        subtitle="Distribuição de aa_orf_length; acima de 100 aa fica fora da definição usual de sORF"
        icon={<Ruler className="w-5 h-5 text-emerald-600" />}
      >
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={stats.lengths} margin={{ top: 10, right: 10, left: 0, bottom: 0 }}>
            <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
            <XAxis dataKey="name" tick={{ fontSize: 11 }} />
            <YAxis tick={{ fontSize: 11 }} />
            <Tooltip formatter={(val: any) => [fmt(Number(val)), 'sORFs']} contentStyle={{ borderRadius: '8px', fontSize: '12px' }} />
            <Bar dataKey="total" radius={[4, 4, 0, 0]}>
              {stats.lengths.map((entry, index) => (
                <Cell key={`cell-${index}`} fill={entry.name === '> 100' ? '#ef4444' : '#10b981'} />
              ))}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </ChartCard>

    </div>
  );
};
