import type { Obstaculo } from '../api/colaboracao'
import { rotuloCategoria } from './categorias'
import { formatarData } from './passo'

/** Quanto do caminho a API olha para cada lado (services/obstaculos.py). */
export const RAIO_CAMINHO_M = 100

/** O que a rota faz com o obstáculo: a mesma regra do backend, sem prometer desvio. */
const TEXTO_EFEITO: Record<Obstaculo['efeito'], string> = {
  intransponivel: 'Bloqueia a passagem. A rota desvia dele sempre que encontra outro caminho.',
  dificulta: 'Dificulta a passagem, mas não bloqueia a rota.',
  pendente: 'Aguardando confirmação. Ainda não muda a rota.',
  informativo: 'Só informação: não muda a rota.',
}

export function textoEfeitoObstaculo(o: Pick<Obstaculo, 'efeito'>): string {
  return TEXTO_EFEITO[o.efeito]
}

export function textoDistanciaObstaculo(o: Pick<Obstaculo, 'distancia_m'>): string {
  const m = Math.round(o.distancia_m)
  return m < 5 ? 'no caminho' : `a ${m} m do caminho`
}

export function textoFonteObstaculo(o: Pick<Obstaculo, 'origem' | 'data_referencia'>): string {
  return `Fonte: ${o.origem === 'colaborativa' ? 'colaboradores' : 'SP156'}, ${formatarData(o.data_referencia)}.`
}

/** "Obstáculo 2, Buraco, a 12 m do caminho": o número é o do marcador no mapa. */
export function nomeObstaculo(o: Pick<Obstaculo, 'categoria' | 'distancia_m'>, numero: number): string {
  return `Obstáculo ${numero}, ${rotuloCategoria(o.categoria)}, ${textoDistanciaObstaculo(o)}`
}
