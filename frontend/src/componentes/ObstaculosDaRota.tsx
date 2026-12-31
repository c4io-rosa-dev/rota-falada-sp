import { useRef, useState } from 'react'
import { Link } from 'react-router'
import type { ErroApi } from '../api/base'
import type { Obstaculo } from '../api/colaboracao'
import { rotuloCategoria } from '../dados/categorias'
import { nomeObstaculo, RAIO_CAMINHO_M, textoDistanciaObstaculo, textoEfeitoObstaculo, textoFonteObstaculo } from '../dados/obstaculos'
import { Placa } from './Placa'

const VISIVEIS = 10

type Props = {
  obstaculos: Obstaculo[] | null
  erro: ErroApi | null
  aoTentarDeNovo: () => void
  /** Só com o mapa aberto. */
  aoVerNoMapa?: (numero: number) => void
  numeroNoMapa: number | null
}

/**
 * O texto do que o mapa marca: nenhum dado existe só no mapa (PRODUCT.md). O número da lista é o
 * do marcador. Não anuncia ao chegar: a região viva é do resultado da rota.
 */
export function ObstaculosDaRota({ obstaculos, erro, aoTentarDeNovo, aoVerNoMapa, numeroNoMapa }: Props) {
  const [todos, setTodos] = useState(false)
  const titulo = useRef<HTMLHeadingElement>(null)
  const visiveis = todos ? obstaculos : obstaculos?.slice(0, VISIVEIS)

  return (
    <section className="obstaculos" aria-labelledby="titulo-obstaculos">
      <h3 id="titulo-obstaculos" ref={titulo} tabIndex={-1} className="letreiro resultado__subtitulo">
        Obstáculos perto do caminho
      </h3>
      {!obstaculos && !erro && <p>Buscando obstáculos…</p>}
      {erro && (
        <>
          <p>Não foi possível buscar os obstáculos. A rota e os passos continuam valendo.</p>
          <Placa
            onClick={() => {
              titulo.current?.focus()
              aoTentarDeNovo()
            }}
          >
            Buscar obstáculos de novo
          </Placa>
        </>
      )}
      {obstaculos?.length === 0 && (
        <p>Nenhum obstáculo registrado a até {RAIO_CAMINHO_M} m do caminho. Isso não quer dizer que não haja.</p>
      )}
      {visiveis && visiveis.length > 0 && (
        <>
          <p>
            {obstaculos!.length === 1 ? '1 obstáculo registrado' : `${obstaculos!.length} obstáculos registrados`} a até {RAIO_CAMINHO_M} m do
            caminho, da partida à chegada. O número é o mesmo do mapa.
          </p>
          <ol className="obstaculos__lista">
            {visiveis.map((o, i) => (
              <li key={`${o.origem}-${o.id}`} id={`obstaculo-${i + 1}`} tabIndex={-1}>
                <h4 className="letreiro">
                  <span className="medida">{i + 1}</span> {rotuloCategoria(o.categoria)}
                </h4>
                <p>
                  <span className="medida">{textoDistanciaObstaculo(o)}</span>. {textoEfeitoObstaculo(o)} {textoFonteObstaculo(o)}
                </p>
                {(aoVerNoMapa || o.origem === 'colaborativa') && (
                  <div className="obstaculos__acoes">
                    {aoVerNoMapa && (
                      <Placa
                        aria-current={numeroNoMapa === i + 1 || undefined}
                        aria-label={`Ver no mapa: ${nomeObstaculo(o, i + 1)}`}
                        onClick={() => aoVerNoMapa(i + 1)}
                      >
                        Ver no mapa
                      </Placa>
                    )}
                    {/* o id oficial não é de barreira_colaborativa: só a colaborativa tem ficha */}
                    {o.origem === 'colaborativa' && (
                      <Link className="alvo" to={`/barreiras/${o.id}`} aria-label={`Ver e votar: ${nomeObstaculo(o, i + 1)}`}>
                        Ver e votar
                      </Link>
                    )}
                  </div>
                )}
              </li>
            ))}
          </ol>
          {obstaculos!.length > visiveis.length && (
            <Placa
              onClick={() => {
                titulo.current?.focus()
                setTodos(true)
              }}
            >
              {`Mostrar todos os ${obstaculos!.length} obstáculos`}
            </Placa>
          )}
        </>
      )}
    </section>
  )
}
