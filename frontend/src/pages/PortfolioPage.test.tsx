/**
 * PortfolioPage.test.tsx — La aritmética de cerrar una posición.
 *
 * El cierre parcial es donde el portfolio toca dinero de verdad: decide cuántos
 * tokens se venden. Los tests fijan dos fallos medidos sobre la fórmula
 * anterior, `Number.parseFloat((openQty * pct / 100).toFixed(10))`, que con
 * cantidades de cripto —8 decimales de serie, a veces más— rompía por los dos
 * lados a la vez:
 *
 *   POLVO: abierto 0.123456789123, el 100 % daba 0.1234567891 y dejaba 2.3e-11
 *     sin cerrar. Como `isFullClose` compara `>= openQty`, el cierre pasaba por
 *     parcial y la posición quedaba abierta con un resto incerrable.
 *
 *   PEDIR DE MÁS: abierto 0.000000123456789, el 100 % daba 1.235e-7, más de lo
 *     abierto, y la validación lo rechazaba con «No puedes cerrar más de …»
 *     inmediatamente después de pulsar el 100 %.
 *
 * Los dos salieron de medir la fórmula contra cantidades reales, no de leerla.
 */

import { describe, it, expect } from 'vitest'
import { closeQuantityForPct } from './PortfolioPage'

/** Las cantidades con las que se encontraron los fallos. */
const CON_POLVO = 0.123456789123
const PEDIA_DE_MAS = 0.000000123456789

describe('closeQuantityForPct · el 100 % cierra exactamente lo abierto', () => {
  it('no deja polvo en la cantidad que lo dejaba', () => {
    // Antes: 0.1234567891, con 2.3e-11 abierto para siempre.
    expect(closeQuantityForPct(CON_POLVO, 100)).toBe(CON_POLVO)
  })

  it('no pide de más en la cantidad que lo pedía', () => {
    // Antes: 1.235e-7 > 1.23456789e-7, y la propia validación lo rechazaba.
    expect(closeQuantityForPct(PEDIA_DE_MAS, 100)).toBe(PEDIA_DE_MAS)
  })

  it('es exacto para cualquier cantidad, por muchos decimales que tenga', () => {
    const cantidades = [
      0.123456789123, 1.000000005, 0.00000001, 3.3, 0.1, 12345.678901234,
      0.7, 2.675, 1e-8, 0.000000123456789, 0.1 + 0.2, 1 / 3,
      1e8 + 1 / 3, 1e-18,
    ]
    for (const abierto of cantidades) {
      expect(closeQuantityForPct(abierto, 100), `100 % de ${abierto}`).toBe(abierto)
    }
  })

  it('el cierre total se reconoce como total, no como parcial', () => {
    // `isFullClose` en el componente es `close_quantity >= openQty`. Si el 100 %
    // devolviera un pelo menos, el cierre se trataría de parcial.
    for (const abierto of [CON_POLVO, PEDIA_DE_MAS, 1 / 3]) {
      expect(closeQuantityForPct(abierto, 100) >= abierto).toBe(true)
    }
  })
})

describe('closeQuantityForPct · ningún porcentaje pide más de lo abierto', () => {
  it('se mantiene dentro de lo abierto en todos los porcentajes del panel', () => {
    // La validación del formulario rechaza `close_quantity > openQty`, así que
    // un botón que se pase deja al usuario mirando un error que él no causó.
    const cantidades = [
      0.123456789123, 0.000000123456789, 1 / 3, 1e-8, 0.1 + 0.2, 12345.678901234,
    ]
    for (const abierto of cantidades) {
      for (const pct of [25, 50, 75, 100]) {
        const cierre = closeQuantityForPct(abierto, pct)
        expect(cierre, `${pct} % de ${abierto}`).toBeLessThanOrEqual(abierto)
        expect(cierre, `${pct} % de ${abierto}`).toBeGreaterThan(0)
      }
    }
  })

  it('los porcentajes intermedios siguen siendo proporcionales', () => {
    // Acotar no puede convertir el 25 % en otra cosa cuando no hace falta.
    expect(closeQuantityForPct(4, 25)).toBe(1)
    expect(closeQuantityForPct(4, 50)).toBe(2)
    expect(closeQuantityForPct(4, 75)).toBe(3)
    expect(closeQuantityForPct(10, 50)).toBe(5)
  })

  it('un porcentaje por encima de 100 no cierra más que la posición', () => {
    // Defensa de la función, no un caso del panel: ningún botón manda >100.
    expect(closeQuantityForPct(2, 150)).toBe(2)
  })
})

describe('closeQuantityForPct · entradas imposibles', () => {
  it('una posición sin cantidad abierta no cierra nada', () => {
    expect(closeQuantityForPct(0, 100)).toBe(0)
    expect(closeQuantityForPct(0, 50)).toBe(0)
  })

  it('una cantidad abierta negativa o no numérica no cierra nada', () => {
    // `open_quantity` llega del backend como cadena y se parsea: si llegara
    // vacía o corrupta, el resultado tiene que ser 0, nunca NaN propagado al
    // cuerpo de la petición.
    expect(closeQuantityForPct(-1, 100)).toBe(0)
    expect(closeQuantityForPct(Number.NaN, 100)).toBe(0)
    expect(closeQuantityForPct(Number.POSITIVE_INFINITY, 50)).toBe(0)
  })

  it('nunca devuelve NaN, pase lo que pase', () => {
    for (const abierto of [0, -1, Number.NaN, Number.POSITIVE_INFINITY, 1]) {
      for (const pct of [0, 25, 100, Number.NaN]) {
        expect(Number.isNaN(closeQuantityForPct(abierto, pct))).toBe(false)
      }
    }
  })
})

describe('closeQuantityForPct · la fórmula anterior, como documentación', () => {
  it('deja constancia de por qué el redondeo no servía', () => {
    // Si algún día se piensa en volver a `toFixed`, esto dice qué pasaba.
    const anterior = (q: number, p: number) =>
      Number.parseFloat((q * p / 100).toFixed(10))

    expect(anterior(CON_POLVO, 100)).toBeLessThan(CON_POLVO)      // polvo
    expect(anterior(PEDIA_DE_MAS, 100)).toBeGreaterThan(PEDIA_DE_MAS) // de más

    // Y que la corrección arregla las dos a la vez.
    expect(closeQuantityForPct(CON_POLVO, 100)).toBe(CON_POLVO)
    expect(closeQuantityForPct(PEDIA_DE_MAS, 100)).toBe(PEDIA_DE_MAS)
  })
})
