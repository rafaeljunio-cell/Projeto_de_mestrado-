import React from 'react';
import { Dna, BarChart3, Table2, Info } from 'lucide-react';

export type TabType = 'table' | 'summary' | 'about';

interface HeaderProps {
  activeTab: TabType;
  onTabChange: (tab: TabType) => void;
  orfCount: number;
  articleCount: number;
  speciesCount: number;
}

const fmt = (n: number) => n.toLocaleString('pt-BR');

export const Header: React.FC<HeaderProps> = ({
  activeTab,
  onTabChange,
  orfCount,
  articleCount,
  speciesCount,
}) => {
  const tabs: { id: TabType; label: string; icon: React.ReactNode }[] = [
    { id: 'table', label: 'Dados', icon: <Table2 className="w-3.5 h-3.5" /> },
    { id: 'summary', label: 'Resumo', icon: <BarChart3 className="w-3.5 h-3.5" /> },
    { id: 'about', label: 'Sobre', icon: <Info className="w-3.5 h-3.5" /> },
  ];

  return (
    <header className="bg-slate-900 text-white border-b border-slate-800 shadow-md shrink-0 z-30">
      <div className="max-w-[1920px] mx-auto px-3 sm:px-4 lg:px-6">
        <div className="flex flex-col md:flex-row items-center justify-between py-1.5 gap-2">

          {/* Logo e Título */}
          <div className="flex items-center space-x-2.5 cursor-pointer" onClick={() => onTabChange('table')}>
            <div className="w-8 h-8 rounded-lg bg-emerald-600/20 border border-emerald-500/40 flex items-center justify-center text-emerald-400 shrink-0">
              <Dna className="w-5 h-5 animate-pulse" />
            </div>
            <div>
              <h1 className="text-base font-bold tracking-tight text-white flex items-center gap-1.5 leading-none">
                sORF Plant Metadata{' '}
                <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-emerald-950 text-emerald-400 border border-emerald-700/60 uppercase">
                  Banco integrado
                </span>
              </h1>
              <p className="text-[11px] text-slate-400 mt-0.5 leading-none">
                Pequenos ORFs e micropeptídeos de plantas reunidos de todos os artigos curados
              </p>
            </div>
          </div>

          {/* Contadores do banco */}
          <div className="flex items-center bg-slate-950 p-1 rounded-xl border border-slate-800 shadow-inner text-xs font-semibold">
            <span className="flex items-center gap-1.5 px-3 py-1 rounded-lg bg-emerald-600 text-white shadow-md shadow-emerald-600/30 ring-1 ring-emerald-400">
              <span className="w-2 h-2 rounded-full bg-white" />
              sORFs
              <span className="text-[10px] px-1.5 py-0.2 rounded-full bg-black/30 font-normal">{fmt(orfCount)}</span>
            </span>
            <span className="flex items-center gap-1.5 px-3 py-1 text-slate-300">
              <span className="w-2 h-2 rounded-full bg-blue-500" />
              Artigos
              <span className="text-[10px] px-1.5 py-0.2 rounded-full bg-black/30 font-normal">{fmt(articleCount)}</span>
            </span>
            <span className="flex items-center gap-1.5 px-3 py-1 text-slate-300">
              <span className="w-2 h-2 rounded-full bg-orange-500" />
              Espécies
              <span className="text-[10px] px-1.5 py-0.2 rounded-full bg-black/30 font-normal">{fmt(speciesCount)}</span>
            </span>
          </div>

          {/* Navegação entre Visões */}
          <div className="flex items-center space-x-1 border-l border-slate-800 pl-3">
            {tabs.map((t) => (
              <button
                key={t.id}
                onClick={() => onTabChange(t.id)}
                className={`flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-medium transition-colors ${
                  activeTab === t.id
                    ? 'bg-slate-800 text-white border border-slate-700'
                    : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/50'
                }`}
              >
                {t.icon}
                <span>{t.label}</span>
              </button>
            ))}
          </div>

        </div>
      </div>
    </header>
  );
};
