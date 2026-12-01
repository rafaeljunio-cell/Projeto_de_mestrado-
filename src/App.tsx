import { useState, useEffect, useMemo } from 'react';
import { SorfRecord, ArticleInfo } from './types/sorf';
import { fetchSorfs, fetchArticles, fetchQc, enrichRecords } from './utils/csvParser';
import { Header, TabType } from './components/Header';
import { DataTable } from './components/DataTable';
import { DetailModal } from './components/DetailModal';
import { SummaryDashboard } from './components/SummaryDashboard';
import { AboutPage } from './components/AboutPage';
import { Loader2, AlertCircle } from 'lucide-react';

export default function App() {
  // Aba ativa (?aba=dados|resumo|sobre)
  const [activeTab, setActiveTab] = useState<TabType>(() => {
    const a = new URLSearchParams(window.location.search).get('aba');
    if (a === 'resumo') return 'summary';
    if (a === 'sobre') return 'about';
    return 'table';
  });

  // Dados carregados dos CSVs gerados pelo pipeline
  const [data, setData] = useState<SorfRecord[]>([]);
  const [articles, setArticles] = useState<ArticleInfo[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Registro selecionado para o Modal de Detalhes
  const [selectedRecord, setSelectedRecord] = useState<SorfRecord | undefined>();

  const defaultColumns = useMemo(() => [
    'artigo',
    'species',
    'original_orf_id',
    'orf_type',
    'Chr',
    'Start',
    'End',
    'Strand',
    'aa_orf_length',
    'aa_orf_sequence',
    'evidence',
    'status_qc',
  ], []);

  // Lista dinâmica de todas as colunas
  const allColumns = useMemo(() => {
    const set = new Set<string>();
    data.slice(0, 200).forEach((r) => Object.keys(r).forEach((k) => set.add(k)));
    return Array.from(set).filter((c) => c !== 'chave' && c !== 'mensagens_qc');
  }, [data]);

  // Mantém a aba na URL para poder compartilhar o link
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    params.set('aba', activeTab === 'summary' ? 'resumo' : activeTab === 'about' ? 'sobre' : 'dados');
    window.history.replaceState({}, '', `${window.location.pathname}?${params.toString()}`);
  }, [activeTab]);

  useEffect(() => {
    async function loadData() {
      setIsLoading(true);
      setErrorMsg(null);
      try {
        const baseUrl = (import.meta.env.BASE_URL || '/').replace(/\/$/, '');
        const [sorfs, arts, qc] = await Promise.all([
          fetchSorfs(`${baseUrl}/data/sorfs.csv`),
          fetchArticles(`${baseUrl}/data/artigos.csv`),
          fetchQc(`${baseUrl}/data/qc.csv`),
        ]);
        if (sorfs.length === 0) {
          setErrorMsg('Nenhum dado encontrado em /data/sorfs.csv.');
        } else {
          setData(enrichRecords(sorfs, arts, qc));
          setArticles(arts);
        }
      } catch (err: any) {
        setErrorMsg(`Erro ao carregar os dados: ${err.message}`);
      } finally {
        setIsLoading(false);
      }
    }
    loadData();
  }, []);

  const articleCount = useMemo(() => new Set(data.map((r) => r.artigo)).size, [data]);
  const speciesCount = useMemo(
    () => new Set(data.map((r) => r.species).filter((s) => s && s !== 'NA')).size,
    [data]
  );

  return (
    <div className="h-screen max-h-screen flex flex-col bg-slate-100 font-sans overflow-hidden">
      <Header
        activeTab={activeTab}
        onTabChange={setActiveTab}
        orfCount={data.length}
        articleCount={articleCount}
        speciesCount={speciesCount}
      />

      <main className="flex-1 min-h-0 w-full max-w-[1920px] mx-auto px-3 sm:px-4 lg:px-6 py-2 overflow-hidden flex flex-col">
        {isLoading && (
          <div className="flex-1 flex flex-col items-center justify-center text-slate-500">
            <Loader2 className="w-8 h-8 animate-spin text-emerald-600 mb-2" />
            <span className="text-xs font-medium">Carregando dados biológicos (PapaParse)...</span>
          </div>
        )}

        {!isLoading && errorMsg && (
          <div className="bg-red-50 border border-red-200 text-red-800 p-3 rounded-xl flex items-center gap-3 text-xs shrink-0">
            <AlertCircle className="w-4 h-4 text-red-600 shrink-0" />
            <span>{errorMsg}</span>
          </div>
        )}

        {!isLoading && !errorMsg && (
          <div className="flex-1 min-h-0 flex flex-col overflow-hidden">
            {activeTab === 'table' && (
              <div className="h-full min-h-0 border-t-4 border-emerald-600 rounded-xl overflow-hidden shadow-xs flex flex-col">
                <DataTable
                  data={data}
                  allColumns={allColumns}
                  defaultColumns={defaultColumns}
                  onSelectRecord={setSelectedRecord}
                />
              </div>
            )}

            {activeTab === 'summary' && (
              <div className="h-full min-h-0 overflow-y-auto pr-1">
                <SummaryDashboard data={data} />
              </div>
            )}

            {activeTab === 'about' && (
              <div className="h-full min-h-0 overflow-y-auto pr-1">
                <AboutPage data={data} articles={articles} />
              </div>
            )}
          </div>
        )}
      </main>

      <DetailModal
        isOpen={selectedRecord !== undefined}
        onClose={() => setSelectedRecord(undefined)}
        record={selectedRecord}
      />
    </div>
  );
}
