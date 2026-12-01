# Pipeline de extração (roda no seu computador, com Llama)

O pipeline lê uma pasta do Google Drive com os artigos (PDF e material suplementar),
extrai os dados de sORFs/miPEPs campo a campo com um modelo Llama rodando no próprio
computador (pelo Ollama, gratuito e sem internet), valida tudo e atualiza o site.
Nada roda sozinho: você inicia quando quiser.

## Como a extração funciona

A IA **não escreve nada**. Cada campo do banco vira uma pergunta específica, feita
separadamente, e a resposta é conferida pelo código:

| O que | Como é extraído | Conferência |
|---|---|---|
| DOI e códigos de acesso (GEO, SRA, PRIDE...) | expressão regular, **sem IA** | formato do código |
| Título, citação, espécie, genoma, métodos, tecidos | uma pergunta por campo; a IA só pode **copiar** um trecho dos parágrafos relevantes | a resposta precisa estar no PDF palavra por palavra; senão vira NA e o motivo vai para o relatório |
| ORFs descritas no texto (miPEPs) | 1) quais nomes aparecem; 2) uma pergunta por campo de cada ORF | nomes e respostas precisam estar no texto; a sequência só entra se estiver escrita no artigo |
| Planilhas | uma pergunta **por coluna do banco**: "qual coluna tem X?"; a IA só pode escolher um cabeçalho que existe ou NENHUMA | o código confere o conteúdo (proteína, DNA, número, fita); se não bater, a coluna é recusada |
| Linhas das planilhas | copiadas pelo código (pandas), **sem IA** | tradução nt→aa, tamanhos, coordenadas |
| Cromossomo e transcrito, quando só há Start/End | cruzamento com o GTF suplementar, **sem IA** | só quando a coordenada cai num único cromossomo |

Depois o código padroniza os termos com o vocabulário controlado (`vocab/*.yaml`) e
valida cada ORF. O que der erro vai para `revisao.csv`.

### Validação das sequências (Biopython)

Tradução nt→aa, códons de parada e complemento reverso usam o **Biopython**
(Cock et al., 2009, *Bioinformatics* 25:1422), com a tabela de código genético do
NCBI escolhida em `tabela_genetica` no `config.yaml` (1 = padrão; 11 = plastídeos;
4 = mitocôndria de fungos). Um códon inicial near-cognate (CUG, GUG, ACG...) é lido
como metionina, como acontece no início da tradução.

### Conferências no NCBI (Biopython: Bio.Entrez e Bio.SeqIO)

Com `conferir_ncbi: true` e `ncbi_email` preenchido no `config.yaml`, cada artigo é
conferido nas bases do NCBI, sem IA:

| O que | Base | Resultado |
|---|---|---|
| Espécie extraída | NCBI Taxonomy | TaxID, nome oficial, linhagem e reino (planta ou fungo) em `artigos.csv`; aviso se a espécie não existe ou não é planta nem fungo |
| DOI | PubMed | PMID em `artigos.csv`; erro se o título extraído diferir do PubMed; a citação é completada pelo PubMed quando o artigo não traz uma impressa |
| Acessos citados (GSE, SRR/SRP, PRJNA...) | GEO, SRA, BioProject | erro se o acesso não existir. PXD/MSV (PRIDE, MassIVE) não são do NCBI e não são conferidos |
| Sequência de cada ORF sem íntron | Nucleotide, na montagem do artigo | com `assembly_ncbi: GCF_...` no `meta.yaml`, compara a sequência nas coordenadas; acusa fita trocada ou coordenada errada. Como o NCBI guarda versões antigas dos genomas, a conferência é feita na mesma versão usada pelo artigo |

O NCBI exige um e-mail de contato e limita a 3 consultas por segundo; com a chave
gratuita (`ncbi_api_key`, criada em ncbi.nlm.nih.gov/account), sobe para 10.
`ncbi_max_sequencias` limita quantas ORFs de cada artigo são conferidas no genoma.

### Conferente independente (segunda opinião)

Um segundo modelo, de **outra família**, revisa cada decisão que a IA principal tomou:
cada campo aceito do artigo (com o trecho de onde saiu), cada coluna escolhida nas
planilhas (com valores de exemplo) e cada campo das ORFs do texto. Ele não extrai
nada: responde só **CONFIRMA**, **DISCORDA** ou **INCERTO**. As linhas das planilhas,
o DOI e os acessos saem por código e não precisam de conferência.

* O resultado vai para `conferencia.csv`, e cada discordância vira aviso no relatório.
* O relatório mostra a taxa de concordância entre os dois modelos por artigo, um bom
  indicador complementar ao padrão-ouro curado à mão (que continua sendo a referência).
* Padrão: `qwen2.5:7b` no Ollama (gratuito, local, da Alibaba, independente do Llama).
* Opção: `conferente_provedor: gemini-cli` usa o Gemini CLI do Google em modo não
  interativo. Desde 18/06/2026 o Google não atende mais contas gratuitas no Gemini CLI,
  então ele só funciona com chave de API paga ou licença Gemini Code Assist. O texto
  conferido vai para os servidores do Google: use só com artigos publicados.
* `conferente_provedor: nenhum` desliga a conferência.

## Instalação (uma vez só)

1. **Python 3.10 ou mais novo**: https://www.python.org/downloads/ (no Windows, marque
   "Add Python to PATH" na instalação).
2. **Ollama**: https://ollama.com/download. Ele roda o modelo Llama no seu computador.
3. **Google Drive para computador**: https://www.google.com/drive/download/. Ele faz a
   pasta do Drive aparecer como uma pasta comum (no Windows, normalmente `G:\Meu Drive`).
4. **Este repositório**: baixe pelo GitHub Desktop ou pelo botão Code → Download ZIP.
5. Dê dois cliques em **`instalar.bat`** (Windows) ou rode `./instalar.sh` (Mac/Linux).
   Ele instala as bibliotecas (incluindo o Biopython) e baixa os modelos `llama3.1:8b`
   e `qwen2.5:7b` (cerca de 10 GB no total).

## Uso

1. No Google Drive, crie uma pasta para os artigos e, dentro dela, **uma subpasta por
   artigo** com o PDF e os arquivos suplementares:

   ```
   Meu Drive/Mestrado/artigos/
   ├── P1_Liang2021_milho/
   │   ├── fpls-12-695439.pdf        # o maior PDF é tratado como o artigo
   │   ├── Data_Sheet_1.xlsx
   │   ├── Data_Sheet_2.xlsx
   │   └── meta.yaml                 # opcional: artigo, DOI, species, genome_version
   └── P2_.../
   ```

2. Abra `pipeline/config.yaml` num editor de texto e ajuste `pasta_artigos` para essa pasta.
3. Abra o Ollama.
4. Dê dois cliques em **`rodar_extracao.bat`** (ou `./rodar_extracao.sh`).

Os resultados ficam em `_resultados/`, dentro da própria pasta do Drive:

| Arquivo | Conteúdo |
|---|---|
| `relatorio.md` | resumo por artigo: ORFs, ok/aviso/erro, respostas descartadas, colunas recusadas |
| `sorfs.csv` | as ORFs extraídas, nas 57 colunas do banco |
| `qc.csv` | status de validação e nível de evidência de cada ORF |
| `revisao.csv` | só os registros com erro, para revisar à mão |
| `conferencia.csv` | cada decisão da IA e o veredito do conferente (CONFIRMA, DISCORDA, INCERTO) |
| `termos_nao_mapeados.csv` | termos que o vocabulário ainda não conhece |
| `<artigo>/extracao.json` | trilha de auditoria: cada resposta e o trecho de onde saiu |

Com `publicar_no_site: true`, os dados também vão para `public/data/`. Para o site
mostrar, envie essas mudanças ao GitHub (no GitHub Desktop: Commit e Push).

Rodar de novo é rápido: as respostas ficam guardadas em `_resultados/.cache`, e só
artigos novos ou alterados são consultados.

## Desempenho e escolha do modelo

* Mínimo de 8 GB de RAM; com 16 GB fica confortável. Com placa de vídeo (NVIDIA ou
  Mac M1/M2/M3) é bem mais rápido.
* Cada artigo faz umas 20 a 60 perguntas curtas. Em computador sem placa de vídeo,
  conte de 5 a 30 minutos por artigo.
* `contexto` no `config.yaml`: 16384 para 8 GB de RAM; 32768 se houver memória sobrando.
* Outros modelos gratuitos do Ollama também servem; troque `modelo` no `config.yaml`
  e rode `ollama pull <nome>`. Modelos de 7 a 8 bilhões de parâmetros, como
  `llama3.1:8b` ou `qwen2.5:7b`, são um bom equilíbrio para extração.

## Medir a taxa de acerto

Cure à mão alguns artigos e compare:

```bash
python -m sorf_pipeline evaluate --pred <_resultados>/sorfs.csv --gold curadoria_manual.csv --out avaliacao
```

## Outros comandos

```bash
cd pipeline
python -m sorf_pipeline run --articles "G:/Meu Drive/Mestrado/artigos" --only P1_Liang2021_milho
python -m sorf_pipeline qc --csv ../public/data/sorfs.csv --out ../output/qc_banco   # valida um CSV, sem IA
python -m pytest -q tests                                                         # testes
```

Com uma chave de API (`ANTHROPIC_API_KEY` ou `GEMINI_API_KEY` no ambiente) e
`provedor: auto`, o mesmo pipeline usa a API em vez do modelo local.

## Limites conhecidos

* PDFs escaneados sem camada de texto não são lidos (passe OCR antes).
* Tabelas que estão só como imagem no PDF não são lidas; use a planilha suplementar.
* `orf_type` fica vazio quando o artigo não classifica as ORFs (ex.: chama todas de "sORF").
