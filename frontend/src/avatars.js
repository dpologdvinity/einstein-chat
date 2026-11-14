// Profile picture options for Einstein; `pos` centers the face in the round crop.
export const AVATARS = [
  { id: 'tongue', src: '/einstein-tongue.jpg', label: 'Tongue out (1951)', pos: '50% 45%' },
  { id: 'portrait', src: '/einstein-portrait.jpg', label: 'Portrait', pos: '50% 40%' },
  { id: 'pipe', src: '/einstein-pipe.jpg', label: 'With pipe', pos: '52% 42%' },
  { id: 'nobel', src: '/photos/nobel-1921.jpg', label: 'Nobel portrait (1921)', pos: '50% 35%' },
]
export const DEFAULT_AVATAR = 'tongue'
export const avatarById = (id) => AVATARS.find((a) => a.id === id) || AVATARS[0]

// Einstein was born on 14 March 1879; used to show his age in a chosen year.
export const BIRTH_YEAR = 1879
