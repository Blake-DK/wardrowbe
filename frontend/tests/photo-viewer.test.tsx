import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { PhotoViewer } from '@/components/photo-viewer'

describe('photo viewer', () => {
  it('shows the full photo, zooms in on a tap and links the original', () => {
    render(<PhotoViewer src="/api/v1/images/u/a.jpg?sig=x" alt="Pink skirt" open onOpenChange={() => {}} />)

    const photo = screen.getByRole('img', { name: 'Pink skirt' })
    expect(photo).toHaveAttribute('src', '/api/v1/images/u/a.jpg?sig=x')
    expect(photo.className).toContain('object-contain')

    fireEvent.click(photo)
    expect(photo.className).toContain('w-[250%]')
    expect(screen.getByRole('button', { name: 'zoomOut' })).toBeInTheDocument()

    expect(screen.getByRole('link', { name: 'openOriginal' })).toHaveAttribute('target', '_blank')
  })
})
