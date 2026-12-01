import React, { useMemo } from 'react';
import { BookOpen, Layers, ExternalLink, Dna, Workflow } from 'lucide-react';
import { SorfRecord, ArticleInfo } from '../types/sorf';

interface AboutPageProps {
  data: SorfRecord[];
  articles: ArticleInfo[];
}

const isNa = (v: unknown) => v === undefined || v === null || v === '' || String(v).toUpperCase() === 'NA';

const STEPS = [
  {
    title: 'Leitura',
    text: 'PDF do artigo e todo o material suplementar (planilhas, PDFs, Word) de cada pasta em articles/.',
  },
  {
    title: 'Extração',
    text: 'A IA lê o texto e registra os metadados do artigo e as ORFs citadas, sempre com o trecho literal de origem. Nas planilhas ela só identifica as colunas; o código copia todas as linhas.',
  },
  {
    title: 'Padronização',
    text: 'Os termos originais são convertidos para um vocabulário controlado (orf_type, evidence) e cada registro recebe um nível de evidência.',
  },
  {
    title: 'Validação',
    text: 'Tradução nt→aa, tamanhos, coordenadas, códon de início, trechos citados, DOI (Crossref) e sequência no genoma (Ensembl Plants). O que falha vai para revisão manual.',
  },
];

export const AboutPage: React.FC<AboutPageProps> = ({ data, articles }) => {
  // Lista de artigos: usa artigos.csv; o que faltar é montado a partir dos próprios registros
  const articleList = useMemo(() => {
    const counts = new Map<string, number>();
    const firstRecord = new Map<string, SorfRecord>();
    data.forEach((r) => {
      const a = String(r.artigo);
      counts.set(a, (counts.get(a) || 0) + 1);
      if (!firstRecord.has(a)) firstRecord.set(a, r);
    });
    const byId = new Map(articles.map((a) => [a.artigo, a]));
    return Array.from(counts.keys())
      .sort((a, b) => a.localeCompare(b, 'pt-BR', { numeric: true }))
      .map((id) => {
        const info = byId.get(id);
        const r = firstRecord.get(id);
        return {
          id,
          title: info?.paper_title || (r && !isNa(r.paper_title) ? String(r.paper_title) : 'Título não informado'),
          citation: info?.paper_citation || (r && !isNa(r.paper_citation) ? String(r.paper_citation) : ''),
          doi: info?.DOI || (r && !isNa(r.DOI) ? String(r.DOI) : ''),
          species: info?.species || '',
          genome: info?.genome_version || (r && !isNa(r.original_genome_version) ? String(r.original_genome_version) : ''),
          volume: counts.get(id) || 0,
          pmid: info?.pmid || '',
          taxid: info?.taxid || '',
          reino: info?.reino || '',
        };
      });
  }, [data, articles]);

  return (
    <div className="max-w-5xl mx-auto space-y-8 pb-12">

      {/* Apresentação */}
      <div className="bg-white p-8 rounded-2xl border border-slate-200 shadow-xs">
        <div className="flex items-center gap-3 text-emerald-700 font-bold text-xs uppercase tracking-wider mb-2">
          <Dna className="w-4 h-4" />
          <span>Projeto de Mestrado em Bioinformática</span>
        </div>
        <h2 className="text-2xl font-bold text-slate-900 tracking-tight mb-3">
          Banco Integrado de sORFs e Micropeptídeos em Plantas
        </h2>
        <p className="text-slate-600 leading-relaxed text-sm">
          Este portal reúne, numa única tabela padronizada, os pequenos quadros de leitura aberta (sORFs),
          incluindo os peptídeos codificados em pri-miRNAs (miPEPs), descritos em artigos científicos e
          em seus materiais suplementares. Cada registro segue as mesmas colunas, traz a referência de origem
          e passa por validação automática antes de entrar no banco.
        </p>
      </div>

      {/* Como os dados são gerados */}
      <div className="bg-white p-8 rounded-2xl border border-slate-200 shadow-xs space-y-6">
        <div className="pb-3 border-b border-slate-100">
          <h3 className="text-lg font-bold text-slate-900 flex items-center gap-2">
            <Workflow className="w-5 h-5 text-emerald-600" />
            Como os Dados São Gerados
          </h3>
          <p className="text-xs text-slate-500">
            Pipeline automático executado no GitHub Actions a cada artigo adicionado
          </p>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
          {STEPS.map((s, i) => (
            <div key={s.title} className="p-4 rounded-xl border border-emerald-200 bg-emerald-50/40 space-y-2">
              <div className="flex items-center gap-2 text-emerald-800 font-bold text-sm">
                <span className="w-6 h-6 rounded-full bg-emerald-600 text-white flex items-center justify-center text-xs">{i + 1}</span>
                <span>{s.title}</span>
              </div>
              <p className="text-xs text-slate-600 leading-relaxed">{s.text}</p>
            </div>
          ))}
        </div>

        <div className="p-4 rounded-xl bg-slate-50 border border-slate-200 text-xs text-slate-700 space-y-2">
          <span className="font-bold text-slate-800 block">Identificador de cada registro (coluna chave):</span>
          <div className="p-2.5 bg-slate-900 text-emerald-400 font-mono text-xs rounded-lg">
            chave = artigo + "_" + Chr + "_" + Start + "_" + End + "_" + Strand
          </div>
          <p className="text-slate-500 italic">
            Quando o artigo não informa coordenadas, a chave usa <code className="font-mono">artigo + "_" + original_orf_id</code>.
          </p>
        </div>
      </div>

      {/* Artigos do banco */}
      <div className="bg-white p-8 rounded-2xl border border-slate-200 shadow-xs space-y-4">
        <div className="pb-3 border-b border-slate-100">
          <h3 className="text-lg font-bold text-slate-900 flex items-center gap-2">
            <BookOpen className="w-5 h-5 text-emerald-600" />
            Artigos Incluídos no Banco ({articleList.length})
          </h3>
          <p className="text-xs text-slate-500">
            Publicações curadas cujos dados estão reunidos na tabela
          </p>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {articleList.map((art) => (
            <div key={art.id} className="p-4 rounded-xl border border-slate-200 hover:border-emerald-300 transition-colors bg-slate-50/40 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="px-2.5 py-0.5 rounded-full text-xs font-bold bg-slate-900 text-white">
                  {art.id}
                </span>
                {art.species && (
                  <span className="text-xs font-semibold italic text-emerald-700 bg-emerald-50 px-2 py-0.5 rounded border border-emerald-200">
                    {art.species}
                  </span>
                )}
              </div>
              <h4 className="text-xs font-bold text-slate-800 leading-snug">{art.title}</h4>
              {art.citation && <p className="text-[11px] text-slate-500">{art.citation}</p>}
              {art.genome && (
                <p className="text-[11px] text-slate-500">
                  <Layers className="w-3 h-3 inline mr-1 text-slate-400" />
                  Genoma: {art.genome}
                </p>
              )}
              <div className="flex items-center justify-between pt-2 border-t border-slate-200/60 text-xs">
                <span className="text-slate-600">{art.volume.toLocaleString('pt-BR')} sORFs</span>
                <span className="flex items-center gap-3">
                {art.taxid && (
                  <a
                    href={`https://www.ncbi.nlm.nih.gov/Taxonomy/Browser/wwwtax.cgi?id=${art.taxid}`}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-emerald-700 hover:text-emerald-900 font-semibold text-[11px]"
                    title={art.reino ? `Reino: ${art.reino}` : undefined}
                  >
                    TaxID {art.taxid}
                  </a>
                )}
                {art.pmid && (
                  <a
                    href={`https://pubmed.ncbi.nlm.nih.gov/${art.pmid}/`}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-blue-600 hover:text-blue-800 font-semibold text-[11px]"
                  >
                    PubMed
                  </a>
                )}
                {art.doi && (
                  <a
                    href={`https://doi.org/${art.doi}`}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-blue-600 hover:text-blue-800 flex items-center gap-1 font-semibold text-[11px]"
                  >
                    <span>DOI</span>
                    <ExternalLink className="w-3 h-3" />
                  </a>
                )}
                </span>
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Créditos */}
      <div className="bg-white p-6 rounded-2xl border border-slate-200 shadow-xs flex flex-col sm:flex-row items-center justify-between gap-4">
        <div>
          <h4 className="text-sm font-bold text-slate-900">Equipe de Desenvolvimento e Pesquisa</h4>
          <p className="text-xs text-slate-600 mt-0.5">
            <strong>Rafael Junio Alves</strong> · Universidade Tecnológica Federal do Paraná (UTFPR)
          </p>
          <p className="text-xs text-slate-400 mt-0.5">
            Mestrado em Bioinformática · Genômica Vegetal
          </p>
        </div>
        <div className="text-right">
          <span className="inline-block px-3 py-1 rounded-full text-xs font-semibold bg-slate-100 text-slate-700">
            Versão 2.0.0
          </span>
        </div>
      </div>

    </div>
  );
};
