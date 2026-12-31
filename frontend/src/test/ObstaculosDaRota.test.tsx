import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createRef } from 'react'
import { MemoryRouter } from 'react-router'
import { axe } from 'vitest-axe'
import type { Obstaculo } from '../api/colaboracao'
import { RegiaoViva } from '../componentes/RegiaoViva'
import { ResultadoRota } from '../componentes/ResultadoRota'
import { apiFalsa, erroApi } from './apiFalsa'
import { ROTA } from './fixturasRota'

type PropsMapa = { descricao: string; obstaculos: Obstaculo[] | null; obstaculoSelecionado: number | null }

vi.mock('../componentes/mapa/MapaLeaflet', () => ({
  default: ({ descricao, obstaculos, obstaculoSelecionado }: PropsMapa) => (
    <div role="img" aria-label={descricao} data-obstaculos={obstaculos?.length} data-selecionado={obstaculoSelecionado ?? ''} />
  ),
}))

const CAMINHO = 'POST /api/barreiras/caminho'

function obstaculo(id: number, extras: Partial<Obstaculo> = {}): Obstaculo {
  return {
    id,
    origem: 'colaborativa',
    categoria: 'escada',
    efeito: 'intransponivel',
    lat: -23.59,
    lon: -46.6345,
    distancia_m: 41.2,
    confirmacoes: 2,
    data_referencia: '2026-11-03',
    ...extras,
  }
}

const DOIS = [obstaculo(5), obstaculo(5, { origem: 'oficial', categoria: 'calcada_danificada', efeito: 'dificulta', distancia_m: 1 })]

function renderizar() {
  return render(
    <MemoryRouter>
      <RegiaoViva>
        <ResultadoRota rota={ROTA} origem="Rua A" destino="Rua B" exigenciaPedida={6} calculadaEm="2026-11-09T12:00:00Z" desatualizada={false} tituloRef={createRef()} />
      </RegiaoViva>
    </MemoryRouter>,
  )
}

const secao = () => screen.getByRole('region', { name: 'Obstáculos perto do caminho' })

describe('obstáculos perto do caminho', () => {
  it('lista em texto, sem abrir o mapa; o trajeto vai no corpo, em [lon, lat], nunca na URL', async () => {
    const api = apiFalsa({ [CAMINHO]: Response.json(DOIS) })
    const { container } = renderizar()
    const itens = await within(secao()).findAllByRole('listitem')
    expect(itens[0]).toHaveTextContent('1 Escadaa 41 m do caminho. Bloqueia a passagem. A rota desvia dele sempre que encontra outro caminho. Fonte: colaboradores, 03/11/2026.')
    expect(itens[1]).toHaveTextContent('2 Calçada danificadano caminho. Dificulta a passagem, mas não bloqueia a rota. Fonte: SP156')
    expect(within(itens[0]).getByRole('link', { name: /^Ver e votar: Obstáculo 1, Escada/ })).toHaveAttribute('href', '/barreiras/5')
    // o id oficial é de outra tabela: levaria à ficha errada
    expect(within(itens[1]).queryByRole('link')).toBeNull()
    expect(within(secao()).queryByRole('button')).toBeNull()

    const [chamada] = api.de(CAMINHO)
    expect(chamada.url).not.toContain('?')
    expect(JSON.parse(String(chamada.init.body))).toEqual({ coordenadas: ROTA.geometria.coordinates })
    expect(chamada.init.headers).not.toHaveProperty('Authorization')
    expect((await axe(container)).violations).toEqual([])
  })

  it('nenhum registro não vira "sem obstáculos"', async () => {
    apiFalsa({ [CAMINHO]: Response.json([]) })
    renderizar()
    expect(await within(secao()).findByText(/Nenhum obstáculo registrado a até 100 m.*não quer dizer que não haja/)).toBeInTheDocument()
  })

  it('a falha não derruba a rota, e tentar de novo busca outra vez sem perder o foco', async () => {
    let vez = 0
    apiFalsa({ [CAMINHO]: () => (vez++ === 0 ? erroApi(503, 'fora') : Response.json(DOIS)) })
    renderizar()
    await userEvent.click(await within(secao()).findByRole('button', { name: 'Buscar obstáculos de novo' }))
    expect(screen.getByRole('heading', { name: 'Obstáculos perto do caminho' })).toHaveFocus()
    expect(await within(secao()).findAllByRole('listitem')).toHaveLength(2)
    expect(screen.getByRole('heading', { level: 3, name: 'Passos' })).toBeInTheDocument()
  })

  it('mostra 10 e abre o resto a pedido', async () => {
    apiFalsa({ [CAMINHO]: Response.json(Array.from({ length: 12 }, (_, i) => obstaculo(i + 1))) })
    renderizar()
    expect(await within(secao()).findAllByRole('listitem')).toHaveLength(10)
    await userEvent.click(within(secao()).getByRole('button', { name: 'Mostrar todos os 12 obstáculos' }))
    expect(within(secao()).getAllByRole('listitem')).toHaveLength(12)
  })

  it('com o mapa aberto, "Ver no mapa" seleciona, anuncia e sai de cena ao ver um passo', async () => {
    apiFalsa({ [CAMINHO]: Response.json(DOIS) })
    renderizar()
    await within(secao()).findAllByRole('listitem')
    await userEvent.click(screen.getByRole('button', { name: 'Mostrar mapa' }))
    const mapa = await screen.findByRole('img', { name: /Mapa ilustrativo/ })
    expect(mapa).toHaveAttribute('data-obstaculos', '2')
    await userEvent.click(await screen.findByRole('button', { name: /^Ver no mapa: Obstáculo 2/ }))
    expect(mapa).toHaveAttribute('data-selecionado', '2')
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Mapa no obstáculo 2.'), { timeout: 3000 })
    expect(screen.getByRole('link', { name: 'Voltar ao obstáculo 2 na lista' })).toHaveAttribute('href', '#obstaculo-2')
    await userEvent.click(screen.getByRole('button', { name: 'Ver o passo 2 no mapa' }))
    expect(mapa).toHaveAttribute('data-selecionado', '')
    expect(screen.getByRole('link', { name: 'Voltar ao passo 2 na lista' })).toBeInTheDocument()
  })
})
