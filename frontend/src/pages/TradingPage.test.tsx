/**
 * TradingPage.test.tsx — La pantalla desde la que se manda dinero real.
 *
 * Esta es la única superficie de la aplicación en la que una persona envía una
 * orden al mercado con su propio capital. No hay automatismo que la revise
 * después: lo que salga de aquí se ejecuta.
 *
 * Los tests fijan lo que la guarda anterior dejaba pasar, medido antes de
 * tocarla. La condición era `!amount || (type === 'limit' && !price)`, que sobre
 * una cadena solo descarta la vacía:
 *
 *   "0"        → se enviaba un importe de 0
 *   "-5"       → se enviaba un importe NEGATIVO, y el diálogo de confirmación
 *                llegaba a decir «Comprar -5 BTC»
 *   "abc", " " → se enviaba NaN, que en JSON viaja como null
 *   "Infinity" → se enviaba Infinity, también null en JSON
 *
 * Que el backend rechace esas órdenes después no es excusa: una interfaz que
 * ofrece enviar una orden imposible ya ha fallado, y la que mueve dinero real
 * tiene que fallar antes y en claro.
 */

import { describe, it, expect } from 'vitest'
import { orderProblem, parseOrder } from './TradingPage'

const market = (amount: string) => orderProblem({ amount, price: '', type: 'market' })
const limit = (amount: string, price: string) =>
  orderProblem({ amount, price, type: 'limit' })

describe('orderProblem · lo que la guarda anterior dejaba pasar', () => {
  it('rechaza el importe CERO, que antes se enviaba tal cual', () => {
    expect(market('0')).not.toBeNull()
    expect(market('0.0')).not.toBeNull()
    expect(market('0.000')).not.toBeNull()
  })

  it('rechaza un importe NEGATIVO, el caso más grave', () => {
    // El diálogo de confirmación compone su texto con `amount` sin tocar, así
    // que antes se podía leer «Comprar -5 BTC» justo antes de pulsar enviar.
    expect(market('-5')).not.toBeNull()
    expect(market('-0.001')).not.toBeNull()
  })

  it('rechaza lo que no es un número, que viajaba como NaN', () => {
    for (const basura of ['abc', '   ', '1,5', '--3', 'NaN', '1e']) {
      expect(market(basura), `debería rechazar ${JSON.stringify(basura)}`).not.toBeNull()
    }
  })

  it('rechaza Infinity, que en JSON viaja como null', () => {
    expect(market('Infinity')).not.toBeNull()
    expect(market('-Infinity')).not.toBeNull()
  })

  it('sigue rechazando el campo vacío', () => {
    expect(market('')).not.toBeNull()
    expect(market('   ')).not.toBeNull()
  })
})

describe('orderProblem · lo que sí debe dejar pasar', () => {
  it('acepta importes positivos normales', () => {
    for (const bueno of ['0.001', '1', '12.5', '1e-3', '0.00000001']) {
      expect(market(bueno), `debería aceptar ${bueno}`).toBeNull()
    }
  })

  it('acepta espacios alrededor de un número válido', () => {
    // `Number(' 1 ')` es 1: el usuario que pega un valor con espacios no está
    // cometiendo ningún error.
    expect(market(' 1 ')).toBeNull()
  })

  it('una orden a mercado no necesita precio', () => {
    expect(orderProblem({ amount: '1', price: '', type: 'market' })).toBeNull()
  })
})

describe('orderProblem · el precio límite se valida igual que el importe', () => {
  it('exige precio cuando el tipo es limit', () => {
    expect(limit('1', '')).not.toBeNull()
  })

  it('rechaza un precio límite cero o negativo', () => {
    // Un límite de 0 en una venta se ejecuta contra lo que haya en el libro: es
    // la forma más rápida de regalar una posición.
    expect(limit('1', '0')).not.toBeNull()
    expect(limit('1', '-100')).not.toBeNull()
  })

  it('rechaza un precio límite que no es un número', () => {
    expect(limit('1', 'abc')).not.toBeNull()
    expect(limit('1', 'Infinity')).not.toBeNull()
  })

  it('acepta un límite positivo', () => {
    expect(limit('1', '60000')).toBeNull()
    expect(limit('0.5', '0.00001')).toBeNull()
  })

  it('el importe se valida ANTES que el precio', () => {
    // Si los dos están mal, el mensaje habla del importe: es el campo que se
    // rellena primero y arreglarlo primero es el orden natural.
    expect(limit('-1', '-1')).toBe('La cantidad tiene que ser mayor que cero.')
  })
})

describe('parseOrder · UN solo parseo, validación y envío', () => {
  /**
   * El hallazgo central de este fichero, y no salió de razonar sino de que un
   * test rojo señalara `0x10`.
   *
   * La primera versión validaba con `Number` mientras el envío seguía usando
   * `Number.parseFloat`, y los dos NO coinciden. Dos parseos distintos sobre el
   * mismo campo, en la pantalla que manda dinero real, es la clase de
   * divergencia que cuesta una orden equivocada.
   */

  it('los dos parseos de JavaScript divergen, y por eso hay que unificar', () => {
    // La prueba de que el problema era real, escrita como documentación
    // ejecutable: si algún día dejan de divergir, este test lo dirá.
    expect(Number('0x10')).toBe(16)
    expect(Number.parseFloat('0x10')).toBe(0)
    expect(Number('12abc')).toBeNaN()
    expect(Number.parseFloat('12abc')).toBe(12)
  })

  it('devuelve el número ya convertido, para que el envío no lo re-parsee', () => {
    const orden = parseOrder({ amount: '0.25', price: '', type: 'market' })
    expect(orden.problem).toBeNull()
    expect(orden.amount).toBe(0.25)
  })

  it('el precio límite también viaja convertido', () => {
    const orden = parseOrder({ amount: '1', price: '60000', type: 'limit' })
    expect(orden.price).toBe(60000)
  })

  it('una orden a mercado no trae precio, ni siquiera como undefined explícito',
    () => {
      // El envío hace `...(orden.price !== undefined ? {price} : {})`, así que un
      // `price: undefined` colado mandaría la clave en el cuerpo JSON.
      const orden = parseOrder({ amount: '1', price: '999', type: 'market' })
      expect(orden.price).toBeUndefined()
    })

  it('rechazar no deja un número aprovechable por accidente', () => {
    // Si `problem` no es null, `amount` tiene que ser inservible: así un fallo
    // en el orden de las comprobaciones del que llama no envía un número real.
    const orden = parseOrder({ amount: '-5', price: '', type: 'limit' })
    expect(orden.problem).not.toBeNull()
    expect(Number.isNaN(orden.amount)).toBe(true)
  })

  it('`12abc` se rechaza, en vez de enviarse como 12', () => {
    // Con `parseFloat` una errata se convertía en una orden de 12 sin avisar.
    expect(parseOrder({ amount: '12abc', price: '', type: 'market' }).problem)
      .not.toBeNull()
  })

  it('orderProblem y parseOrder nunca pueden discrepar', () => {
    for (const a of ['', '0', '-5', '1', '12.5', 'abc', 'Infinity', ' 2 ']) {
      const draft = { amount: a, price: '', type: 'market' as const }
      expect(orderProblem(draft)).toBe(parseOrder(draft).problem)
    }
  })
})

describe('orderProblem · el motivo es legible', () => {
  it('devuelve un texto, no un booleano, para poder escribirlo al lado', () => {
    // Un botón gris sin explicación es la peor forma de decir que no.
    const motivo = market('-5')
    expect(typeof motivo).toBe('string')
    expect(motivo!.length).toBeGreaterThan(10)
  })

  it('distingue el motivo del importe del motivo del precio', () => {
    expect(market('0')).not.toBe(limit('1', '0'))
  })

  it('null significa enviable, y es el único valor que lo significa', () => {
    expect(market('1')).toBeNull()
    expect(market('0')).not.toBeNull()
  })
})
