import { describe, expect, it } from 'vitest'
import { shopForBrand, shopLabel } from '@/lib/shop-match'

const SITES = [
  'en-ae.6thstreet.com',
  'next.ae',
  'next.co.uk',
  'marksandspencer.ae',
  'ae.hm.com',
  'hm.com',
  'stories.com',
  'charleskeith.ae',
  'me.manieredevoir.com',
  'rogueseason.com.au',
  'cos.com',
]

describe('shopLabel', () => {
  it('names the brand in a domain', () => {
    expect(shopLabel('en-ae.6thstreet.com')).toBe('6thstreet')
    expect(shopLabel('next.co.uk')).toBe('next')
    expect(shopLabel('rogueseason.com.au')).toBe('rogueseason')
    expect(shopLabel('ae.hm.com')).toBe('hm')
  })
})

describe('shopForBrand', () => {
  it('finds the first listed shop for a brand', () => {
    expect(shopForBrand('Next', SITES)).toBe('next.ae')
    expect(shopForBrand('H&M', SITES)).toBe('ae.hm.com')
    expect(shopForBrand('Marks & Spencer', SITES)).toBe('marksandspencer.ae')
    expect(shopForBrand('Charles & Keith', SITES)).toBe('charleskeith.ae')
    expect(shopForBrand('Manière De Voir', SITES)).toBe('me.manieredevoir.com')
    expect(shopForBrand('& Other Stories', SITES)).toBe('stories.com')
    expect(shopForBrand('COS', SITES)).toBe('cos.com')
  })

  it('needs the name typed in full and leaves unknown brands alone', () => {
    expect(shopForBrand('Nex', SITES)).toBeNull()
    expect(shopForBrand('Cosmos', SITES)).toBeNull()
    expect(shopForBrand('Acme', SITES)).toBeNull()
    expect(shopForBrand('', SITES)).toBeNull()
  })
})
