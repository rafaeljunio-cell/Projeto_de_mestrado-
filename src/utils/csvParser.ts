import Papa from 'papaparse';
import { SorfRecord, ArticleInfo, QcRecord } from '../types/sorf';

async function fetchCsv<T>(url: string, optional = false): Promise<T[]> {
  try {
    const response = await fetch(url);
    if (!response.ok) {
      if (optional) return [];
      throw new Error(`Falha ao carregar CSV (${response.status}): ${url}`);
    }
    const text = await response.text();
    return await new Promise<T[]>((resolve, reject) => {
      Papa.parse<T>(text, {
        header: true,
        skipEmptyLines: 'greedy',
        transformHeader: (header) => header.trim(),
        complete: (results) => resolve(results.data),
        error: (error: Error) => reject(error),
      });
    });
  } catch (err) {
    if (!optional) console.error(`Erro ao carregar dados de ${url}:`, err);
    return [];
  }
}

/** Todas as ORFs do banco (public/data/sorfs.csv, gerado pelo pipeline). */
export async function fetchSorfs(url: string): Promise<SorfRecord[]> {
  const rows = await fetchCsv<SorfRecord>(url);
  return rows.filter((row) => row.chave || row.artigo || row.original_orf_id || row.Chr);
}

/** Metadados de cada artigo (opcional). */
export async function fetchArticles(url: string): Promise<ArticleInfo[]> {
  const rows = await fetchCsv<Record<string, string>>(url, true);
  return rows
    .filter((r) => r.artigo)
    .map((r) => ({
      artigo: String(r.artigo).trim(),
      paper_title: r.paper_title || '',
      paper_citation: r.paper_citation || '',
      DOI: r.DOI || '',
      species: r.species || '',
      genome_version: r.genome_version || '',
      n_orfs: parseInt(r.n_orfs, 10) || 0,
      pmid: r.pmid && r.pmid !== 'NA' ? r.pmid : '',
      taxid: r.taxid && r.taxid !== 'NA' ? r.taxid : '',
      reino: r.reino && r.reino !== 'NA' ? r.reino : '',
    }));
}

/** Resultado da validação automática de cada ORF (opcional). */
export async function fetchQc(url: string): Promise<QcRecord[]> {
  const rows = await fetchCsv<Record<string, string>>(url, true);
  return rows
    .filter((r) => r.chave)
    .map((r) => ({
      chave: r.chave,
      status: r.status || '',
      nivel_evidencia: r.nivel_evidencia || '',
      flags: r.flags || '',
      mensagens: r.mensagens || '',
    }));
}

/** Junta espécie (artigos.csv) e status de validação (qc.csv) em cada ORF. */
export function enrichRecords(
  records: SorfRecord[],
  articles: ArticleInfo[],
  qc: QcRecord[]
): SorfRecord[] {
  const speciesByArticle = new Map(articles.map((a) => [a.artigo, a.species]));
  const qcByKey = new Map(qc.map((q) => [q.chave, q]));
  return records.map((r) => {
    const q = qcByKey.get(String(r.chave));
    return {
      ...r,
      species: speciesByArticle.get(String(r.artigo)) || 'NA',
      status_qc: q?.status || 'NA',
      nivel_evidencia: q?.nivel_evidencia || 'NA',
      flags_qc: q?.flags || 'NA',
      mensagens_qc: q?.mensagens || 'NA',
    };
  });
}
